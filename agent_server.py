"""Groq tool-calling agent for the Nucleo board, runs on the laptop.

    python agent_server.py                # real board at 192.168.88.100
    python agent_server.py --mock --cli   # no board, chat in the terminal
"""

import argparse
import json
import os
import random
import re
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import groq
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

MODEL = "openai/gpt-oss-120b"

SYSTEM_PROMPT = """You control a Nucleo F756ZG microcontroller board through tools.
Hardware (all values come from get_board_state):
- Outputs: three user LEDs with PWM brightness 0-100 %: green = LD1, blue = LD2, red = LD3.
  "On" means 100 %, "off" means 0 %, "lights" without a colour means all LEDs.
- Analog inputs A0-A5: voltages 0-3.3 V (12-bit ADC). Unconnected pins show random noise.
- temp: temperature from a sensor on A3 (-35..60 C mapped onto 0..3.3 V).
- chip_temp: the STM32's internal temperature sensor in C; vdda: its supply voltage in V.
- Digital inputs D2-D7 with pull-ups: 1 = open, 0 = connected to GND ("low").
- button: blue user button B1, 1 while held down.
- uptime (seconds since boot) and requests (HTTP requests served).
Users may say things like "turn on the lights", "dim the red one", "which pins are low?",
or give conditions ("if A0 is above 1.5 V, ...").
Values change all the time: for any question or condition about the board, call
get_board_state again in this turn - never reuse readings from earlier messages.
Act by calling the tools - never claim you did something without calling a tool.
Only call set_led when the user's latest message asks to change an LED. A question
("which pins are low?", "how hot is it?") must only read values and never change outputs.
Reply in one or two short sentences of plain text (no markdown, no asterisks)
saying what you did and the resulting state.
If a request is impossible with this hardware, say so briefly."""


def tool(name, description, properties=None, required=None):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties or {},
                "required": required or [],
            },
        },
    }


TOOLS = [
    tool("get_board_state",
         "Read all board values: LED brightnesses, analog pin voltages, temperatures, digital inputs, button, uptime."),
    tool("set_led",
         "Set the PWM brightness of one LED, or all LEDs, in percent. 0 = off, 100 = full on.",
         {"led": {"type": "string", "enum": ["green", "blue", "red", "all"]},
          "percent": {"type": "integer", "minimum": 0, "maximum": 100}},
         ["led", "percent"]),
]


class Board:
    def __init__(self, url):
        self.url = url.rstrip("/")

    def _get(self, path, params=None):
        q = "?" + urllib.parse.urlencode(params) if params else ""
        with urllib.request.urlopen(self.url + path + q, timeout=5) as r:
            return json.loads(r.read())

    def state(self):
        return self._get("/api/state")

    def set(self, led, pwm):
        return self._get("/api/set", {"led": led, "pwm": pwm})


class MockBoard:
    def __init__(self):
        self.leds = {"green": 0, "blue": 0, "red": 0}

    def state(self):
        return {"leds": dict(self.leds), "temp": round(22 + random.uniform(-1.5, 1.5), 1),
                "analog": {"A0": 1.65, "A1": 0.02, "A2": 3.3, "A3": 1.98, "A4": 0.4, "A5": 0.0},
                "inputs": {"D2": 1, "D3": 0, "D4": 1, "D5": 1, "D6": 1, "D7": 1},
                "chip_temp": 36.2, "vdda": 3.3, "button": 0, "uptime": 123, "requests": 0}

    def set(self, led, pwm):
        for n in (self.leds if led == "all" else [led]):
            self.leds[n] = pwm
        print("[mock board]", self.leds)
        return self.state()


def run_tool(board, name, args):
    try:
        if name == "get_board_state":
            out = board.state()
        elif name == "set_led":
            led = str(args["led"]).lower()
            if led not in ("green", "blue", "red", "all"):
                return "Error: led must be green, blue, red or all"
            out = board.set(led, max(0, min(100, int(args["percent"]))))
        else:
            return f"Error: unknown tool {name}"
        return json.dumps(out)
    except urllib.error.HTTPError as e:
        return f"Error from board: {e.read().decode(errors='replace')}"
    except (urllib.error.URLError, OSError) as e:
        return f"Error: board unreachable ({e})"
    except (KeyError, ValueError, TypeError) as e:
        return f"Error: bad arguments ({e})"


def clean_reply(text):
    text = (text or "Done.").replace(" ", " ").replace(" ", " ").strip()
    # gpt-oss sometimes repeats its answer with no space ("...10%.All LEDs set...")
    m = re.search(r"[.!?](?=[A-Z])", text)
    return text[:m.end()] if m else text


class Agent:
    def __init__(self, board):
        self.board = board
        self.client = groq.Groq()
        self.history = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.lock = threading.Lock()

    def reset(self):
        with self.lock:
            del self.history[1:]

    def chat(self, text):
        with self.lock:
            saved = len(self.history)
            try:
                return self._chat(text)
            except Exception:
                del self.history[saved:]
                raise

    def _chat(self, text):
        self.history.append({"role": "user", "content": text})
        for _ in range(8):
            resp = self.client.chat.completions.create(
                model=MODEL,
                messages=self.history,
                tools=TOOLS,
                tool_choice="auto",
                temperature=0.2,
            )
            msg = resp.choices[0].message

            entry = {"role": "assistant", "content": msg.content or ""}
            if msg.tool_calls:
                entry["tool_calls"] = [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in msg.tool_calls
                ]
            self.history.append(entry)

            if not msg.tool_calls:
                return clean_reply(msg.content)

            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                out = run_tool(self.board, tc.function.name, args)
                print(f"[tool] {tc.function.name}({args}) -> {out}")
                self.history.append({"role": "tool", "tool_call_id": tc.id, "content": out})
        return "Stopped: too many steps."


def make_handler(agent):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

        def do_GET(self):
            self._send(200, {"status": "agent running"})

        def do_POST(self):
            if self.path == "/reset":
                agent.reset()
                return self._send(200, {"reply": "Conversation cleared."})
            if self.path != "/chat":
                return self._send(404, {"error": "not found"})
            try:
                n = int(self.headers.get("Content-Length", 0))
                text = json.loads(self.rfile.read(n))["message"]
            except (ValueError, KeyError):
                return self._send(400, {"error": "send JSON {\"message\": \"...\"}"})
            print(f"[user] {text}")
            try:
                reply = agent.chat(text)
            except groq.APIConnectionError:
                return self._send(502, {"error": "Laptop can't reach the Groq API - check internet."})
            except groq.AuthenticationError:
                return self._send(502, {"error": "Invalid or missing GROQ_API_KEY."})
            except groq.RateLimitError:
                return self._send(429, {"error": "Groq free-tier rate limit hit - wait a moment and retry."})
            except groq.APIStatusError as e:
                return self._send(502, {"error": f"Groq API error {e.status_code}: {e.message}"})
            print(f"[agent] {reply}")
            self._send(200, {"reply": reply})

    return Handler


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--board", default="http://192.168.88.100", help="board base URL")
    p.add_argument("--port", type=int, default=5000)
    p.add_argument("--mock", action="store_true", help="simulate the board")
    p.add_argument("--cli", action="store_true", help="chat in the terminal instead of serving HTTP")
    a = p.parse_args()

    # Windows console is cp1252 by default
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    agent = Agent(MockBoard() if a.mock else Board(a.board))

    if a.cli:
        print("Type commands (Ctrl+C to quit).")
        while True:
            print("agent>", agent.chat(input("you> ")))
    else:
        print(f"Agent listening on http://0.0.0.0:{a.port}  (board: {'MOCK' if a.mock else a.board})")
        ThreadingHTTPServer(("0.0.0.0", a.port), make_handler(agent)).serve_forever()


if __name__ == "__main__":
    main()
