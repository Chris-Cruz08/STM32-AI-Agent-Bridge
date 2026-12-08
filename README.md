# STM32 AI Agent Bridge

Control real hardware by chatting with it. This project connects an **STM32 Nucleo F756ZG** running MicroPython to an **LLM agent** that reads the board's sensors and drives its outputs through tool calls.

Type *"if A0 is above 1.5 V turn red on"* into the board's web page. The agent reads the live pin values, decides what to do, sets the LED over the board's API, and replies with what it did.

![Control panel](docs/images/control-panel.png)

## How it works

```
 Browser                     STM32 Nucleo F756ZG                  Laptop
┌──────────────┐  HTTP    ┌────────────────────────┐   HTTP    ┌──────────────────┐   API   ┌──────────────┐
│ control page │ ───────► │ MicroPython web server │ ◄──────── │  agent_server.py │ ──────► │ gpt-oss-120b │
│  + chat box  │          │ /api/state  /api/set   │  tools    │  tool-call loop  │ ◄────── │   on Groq    │
└──────┬───────┘          └────────────────────────┘           └────────▲─────────┘         └──────────────┘
       │                         POST /chat                             │
       └────────────────────────────────────────────────────────────────┘
```

1. The board serves the control panel and a small JSON API over Ethernet.
2. The page polls `/api/state` every second and sends chat messages to the agent on the laptop.
3. The agent passes the conversation and two tools to the LLM: `get_board_state` and `set_led`.
4. Each tool call becomes a real HTTP request to the board. The result goes back to the model until it has a final answer.

## Features

**Hardware (board side)**
- 3 user LEDs with 2 kHz PWM brightness control (TIM1 CH2N, TIM4 CH2, TIM12 CH1)
- 6 analog inputs (A0-A5, 12-bit ADC), with A3 mapped to a -35..60 °C temperature sensor
- Internal MCU temperature sensor and VDDA supply voltage
- 6 digital inputs (D2-D7) with pull-ups, plus the blue user button
- Raw socket HTTP server written from scratch in MicroPython, with a live terminal-style dashboard

**Agent (laptop side)**
- Natural-language control: *"dim the red one to 30%"*, *"which pins are low?"*, *"how hot is the chip?"*
- Conditional commands evaluated on live readings: *"if D2 is grounded turn off red"*
- Always re-reads the board before answering, so it never acts on stale values
- Read-only questions never change outputs
- Mock board and terminal mode for development without hardware
- Handles Groq rate limits, auth errors and an unreachable board cleanly

## Screenshots

**Chatting with the board.** The agent answers questions and runs conditional commands against live sensor data.

![Agent chat](docs/images/agent-chat.png)

**Tool calls behind a conditional command.** The agent reads the state, checks both conditions and sets two LEDs.

![Agent tool calls](docs/images/agent-tool-calls.png)

**Board console in Thonny** while serving requests.

![Board log](docs/images/board-log.png)

## Flowcharts

| Board web server | Agent loop |
|:---:|:---:|
| ![Board flow](docs/images/flow-board.png) | ![Agent flow](docs/images/flow-agent.png) |

## Board API

| Request | Effect |
|---|---|
| `GET /api/state` | All LED, analog, digital and system values as JSON |
| `GET /api/set?led=red&pwm=40` | Set one LED to 40 % (`led` = `green`, `blue`, `red`, `all`) |
| `GET /api/set?led=all&state=on` | `on` = 100 %, `off` = 0 % |

Example `/api/state` response:

```json
{
  "leds": {"green": 100, "blue": 0, "red": 100},
  "analog": {"A0": 0.01, "A1": 1.35, "A2": 1.91, "A3": 3.3, "A4": 3.09, "A5": 0.65},
  "temp": 60.0,
  "inputs": {"D2": 0, "D3": 1, "D4": 1, "D5": 1, "D6": 1, "D7": 1},
  "button": 0,
  "chip_temp": 32.8,
  "vdda": 3.3,
  "uptime": 870,
  "requests": 859
}
```

## Getting started

### Requirements

- STM32 Nucleo F756ZG with MicroPython firmware
- Ethernet connection between the board and the laptop
- Python 3.12+ and [uv](https://github.com/astral-sh/uv)
- A free [Groq API key](https://console.groq.com/keys)

### 1. Board

1. Open `main.py` and set `BOARD_IP` and `AGENT_URL` to match your network.
2. Run it from [Thonny](https://thonny.org/), or save it to the board as `main.py` so it starts on boot.
3. Open `http://<BOARD_IP>` in a browser.

### 2. Agent

```bash
git clone https://github.com/Chris-Cruz08/STM32-AI-Agent-Bridge.git
cd STM32-AI-Agent-Bridge
uv sync
cp .env.example .env        # add your GROQ_API_KEY
uv run agent_server.py --board http://192.168.88.100
```

The agent status on the page switches to **online**, and the chat box is live.

### No board? Use the mock

```bash
uv run agent_server.py --mock --cli
```

This chats with a simulated board in the terminal.

## Project structure

```
├── main.py            # MicroPython web server + control panel (runs on the board)
├── agent_server.py    # LLM tool-calling agent + HTTP server (runs on the laptop)
├── pyproject.toml
├── uv.lock
├── .env.example
└── docs/images/       # screenshots and flowcharts
```

## Tech stack

STM32F756ZG · MicroPython · raw sockets · PWM timers · ADC · Python · Groq API · gpt-oss-120b · LLM tool calling · HTML/CSS/JS
