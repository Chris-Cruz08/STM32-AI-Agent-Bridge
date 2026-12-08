# Nucleo F756ZG web server (MicroPython), runs on the board.
#
# GET /api/state                  -> LEDs, analog, digital and system values
# GET /api/set?led=red&pwm=40     -> led = green|blue|red|all
# GET /api/set?led=all&state=off

import network
import time
import usocket
from machine import Pin, ADC
from pyb import Timer, ADCAll

try:
    import ujson as json
except ImportError:
    import json

BOARD_IP = '192.168.88.100'
AGENT_URL = 'http://192.168.88.10:5000'

LEDS = {}
_timers = []


def setup_led(name, pin_name, timer_id, channel, inverted=False):
    # green LED is on TIM1 CH2N (complementary), so its duty is inverted
    try:
        t = Timer(timer_id, freq=2000)
        ch = t.channel(channel, Timer.PWM, pin=Pin(pin_name))
        _timers.append(t)
        LEDS[name] = {"ch": ch, "pin": None, "inv": inverted, "pct": 0}
    except Exception as e:
        print('PWM not available for', name, '-> on/off only:', e)
        LEDS[name] = {"ch": None, "pin": Pin(pin_name, Pin.OUT), "inv": False, "pct": 0}
    set_led(name, 0)


def set_led(name, pct):
    pct = max(0, min(100, pct))
    led = LEDS[name]
    if led["ch"]:
        led["ch"].pulse_width_percent(100 - pct if led["inv"] else pct)
    else:
        led["pin"].value(1 if pct > 0 else 0)
    led["pct"] = pct


setup_led("green", "LED1", 1, 2, inverted=True)
setup_led("blue", "LED2", 4, 2)
setup_led("red", "LED3", 12, 1)

ANALOG = {}
for _name in ("A0", "A1", "A2", "A3", "A4", "A5"):
    try:
        ANALOG[_name] = ADC(Pin(_name, Pin.ANALOG))
    except Exception as e:
        print('Analog pin', _name, 'not available:', e)

T_MIN, T_MAX = -35, 60  # A3 temp sensor range over 0..3.3 V

try:
    adc_all = ADCAll(12, 0x70000)  # temp sensor, VREFINT, VBAT
except Exception as e:
    adc_all = None
    print('Internal ADC channels not available:', e)

DIGITAL = {}
for _name in ("D2", "D3", "D4", "D5", "D6", "D7"):
    try:
        DIGITAL[_name] = Pin(_name, Pin.IN, Pin.PULL_UP)
    except Exception as e:
        print('Digital pin', _name, 'not available:', e)

button = Pin("C13", Pin.IN)  # B1

requests_served = 0


def volts(adc):
    return adc.read_u16() * 3.3 / 65535


def get_state():
    analog = {n: round(volts(a), 2) for n, a in ANALOG.items()}
    state = {
        "leds": {n: LEDS[n]["pct"] for n in LEDS},
        "analog": analog,
        "temp": round(T_MIN + analog.get("A3", 0) / 3.3 * (T_MAX - T_MIN), 1),
        "inputs": {n: p.value() for n, p in DIGITAL.items()},
        "button": button.value(),
        "uptime": time.ticks_ms() // 1000,
        "requests": requests_served,
        "chip_temp": None,
        "vdda": None,
    }
    if adc_all:
        try:
            state["chip_temp"] = round(adc_all.read_core_temp(), 1)
            state["vdda"] = round(adc_all.read_vref(), 2)
        except Exception:
            pass
    return state


def apply_command(params):
    name = params.get('led', '').lower()
    names = list(LEDS) if name == 'all' else [name]
    if names[0] not in LEDS:
        return "led must be green, blue, red or all"

    if 'pwm' in params:
        try:
            pct = int(params['pwm'])
        except ValueError:
            return "pwm must be an integer 0..100"
    elif params.get('state', '').lower() in ('on', 'off'):
        pct = 100 if params['state'].lower() == 'on' else 0
    else:
        return "give pwm=0..100 or state=on|off"

    for n in names:
        set_led(n, pct)
    return None


def parse_request(raw):
    try:
        line = raw.decode().split('\r\n')[0]
        target = line.split(' ')[1]
    except Exception:
        return None, {}
    parts = target.split('?', 1)
    params = {}
    if len(parts) == 2:
        for pair in parts[1].split('&'):
            if '=' in pair:
                k, v = pair.split('=', 1)
                params[k] = v
    return parts[0], params


# values get filled in by JS from /api/state, so the page is built once
PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>nucleo-f756zg</title>
<style>
* { box-sizing: border-box; }
html, body { height: 100%; margin: 0; }
body { display: flex; flex-direction: column; background: #0a0f0a; color: #33ff66;
  font-family: Consolas, 'Courier New', monospace; font-size: 14px; }
.bar { display: flex; padding: 8px 16px; background: #0d160d; border-bottom: 1px solid #1b3b1f;
  color: #1f9e46; font-size: 12px; }
.bar .r { margin-left: auto; }
main { flex: 1; width: 100%; max-width: 1600px; margin: 0 auto; padding: 22px 16px; display: flex; flex-direction: column; }
h1 { margin: 0; font-size: 22px; } h1::before { content: '> '; }
.sub { color: #1f9e46; font-size: 12px; margin: 6px 0 20px; }
.grid { flex: 1; display: grid; gap: 20px; grid-template-columns: repeat(3, minmax(0, 1fr)); }
@media (max-width: 1250px) { .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } .chat { grid-column: 1 / -1; } }
@media (max-width: 820px) { .grid { grid-template-columns: minmax(0, 1fr); } .bar .r { display: none; } }
section { border: 1px solid #1b3b1f; border-radius: 6px; padding: 16px; background: #0b120b;
  box-shadow: 0 0 30px rgba(51,255,102,.05) inset; }
h2 { margin: 0 0 8px; font-size: 13px; color: #1f9e46; font-weight: normal; }
h2.gap { margin-top: 24px; }
.note { color: #1f6e36; font-size: 11px; margin-top: 6px; }
.led { display: grid; grid-template-columns: 90px 1fr auto; align-items: center; gap: 4px 12px;
  padding: 10px 0; border-bottom: 1px dashed #1b3b1f; }
.dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 8px; }
.val { color: #b6ffcb; white-space: nowrap; }
.dim { color: #1b3b1f; }
input[type=range] { grid-column: 1 / 4; width: 100%; accent-color: #33ff66; height: 14px; }
.btn { border: 1px solid #33ff66; padding: 1px 9px; margin-left: 6px; font-size: 12px; color: #33ff66;
  cursor: pointer; user-select: none; }
.btn:hover { background: #33ff66; color: #0a0f0a; }
.all { padding-top: 12px; }
.line { display: flex; justify-content: space-between; align-items: center; padding: 8px 0;
  border-bottom: 1px dashed #1b3b1f; }
.big { font-size: 26px; color: #b6ffcb; }
svg { width: 100%; height: 60px; display: block; margin-top: 6px; border-bottom: 1px solid #1b3b1f; }
.pins { display: grid; grid-template-columns: repeat(auto-fill, minmax(70px, 1fr)); gap: 8px; }
.pin { border: 1px solid #1b3b1f; padding: 8px 4px; text-align: center; }
.pin b { display: block; font-size: 20px; margin-top: 2px; }
.pin.lo { border-color: #ffd84d; color: #ffd84d; box-shadow: 0 0 10px rgba(255,216,77,.25); }
.off { color: #ff5555; }
.hot { color: #ffd84d; }
.chat { display: flex; flex-direction: column; min-height: 460px; }
.log { flex: 1; overflow-y: auto; font-size: 13px; padding-right: 4px; }
.m { margin: 5px 0; white-space: pre-wrap; }
.me::before { content: 'you$ '; color: #b6ffcb; }
.bot::before { content: 'agent> '; color: #1f9e46; }
.hint { font-size: 12px; color: #1f9e46; margin-top: 8px; }
.hint a { color: #33ff66; cursor: pointer; text-decoration: underline dotted; margin-right: 10px; }
form { display: flex; border-top: 1px solid #1b3b1f; padding-top: 10px; margin-top: 8px; }
form span { color: #b6ffcb; }
input[type=text] { flex: 1; background: transparent; border: 0; color: #33ff66; font: inherit; outline: none; }
footer { text-align: center; color: #1f6e36; font-size: 11px; padding: 10px; border-top: 1px solid #1b3b1f; }
</style>
</head>
<body>
<div class="bar">root@nucleo-f756zg: ~/web-server<span class="r">%BOARD_IP%</span></div>
<main>
  <h1>nucleo-f756zg control panel</h1>
  <div class="sub">STM32F756ZG &middot; MicroPython &middot; agent: <span id="ag">checking...</span>
    &middot; uptime <span id="up">-</span></div>
  <div class="grid">
    <section>
      <h2># outputs &middot; leds (pwm 2 kHz)</h2>
      <div id="leds"></div>
      <div class="all">ALL <span class="btn" onclick="cmd('led=all&state=on')">ON</span><span class="btn" onclick="cmd('led=all&state=off')">OFF</span><span class="btn" onclick="cmd('led=all&pwm=30')">DIM 30%</span></div>

      <h2 class="gap"># digital inputs</h2>
      <div class="pins" id="dins"></div>
      <div class="note">internal pull-up: 1 = open, 0 = pin connected to GND (try a jumper wire)</div>
      <div class="line"><span>USER BTN B1</span><span class="val">[<span id="btn">--</span>]</span></div>
    </section>

    <section>
      <h2># analog inputs &middot; 12-bit adc, 0-3.3 V</h2>
      <div class="line"><span>TEMP (A3)</span><span class="big"><span id="temp">--</span> &#176;C</span></div>
      <svg viewBox="0 0 300 60" preserveAspectRatio="none"><polyline id="pl" fill="none" stroke="#33ff66" stroke-width="1.5"/></svg>
      <div class="line"><span>min / max</span><span class="val"><span id="tmin">--</span> / <span id="tmax">--</span> &#176;C</span></div>
      <div id="ains"></div>

      <h2 class="gap"># mcu internal</h2>
      <div class="line"><span>CHIP TEMP</span><span class="val"><span id="ctemp">--</span> &#176;C</span></div>
      <div class="line"><span>SUPPLY VDDA</span><span class="val"><span id="vdda">--</span> V</span></div>
    </section>

    <section class="chat">
      <h2># agent</h2>
      <div id="log" class="log"><div class="m bot">ready. tell me what to do with the board in plain words.</div></div>
      <div class="hint">try:
        <a onclick="ask(this.textContent)">all lights on</a>
        <a onclick="ask(this.textContent)">red to 30%</a>
        <a onclick="ask(this.textContent)">how hot is the chip?</a>
        <a onclick="ask(this.textContent)">which input pins are low?</a>
        <a onclick="ask(this.textContent)">if A0 is above 1.5 V turn red on</a></div>
      <form id="chatf"><span>you$&nbsp;</span><input type="text" id="msg" autocomplete="off" autofocus></form>
    </section>
  </div>
</main>
<footer>Programming of Embedded Systems &middot; Laboratory work No.5 &middot; requests served: <span id="req">0</span></footer>
<script>
var AGENT = '%AGENT_URL%';
var COLORS = { green: '#33ff66', blue: '#4d9fff', red: '#ff5555' };
var hist = [], built = false, log = document.getElementById('log'), msg = document.getElementById('msg');
function $(id) { return document.getElementById(id); }

var h = '';
for (var k in COLORS) {
  h += '<div class="led"><span><i class="dot" id="d_' + k + '" style="background:' + COLORS[k] + ';color:' + COLORS[k] + '"></i>' +
       k.toUpperCase() + '</span><span class="val" id="m_' + k + '"></span><span>' +
       '<span class="btn" onclick="cmd(\'led=' + k + '&pwm=100\')">ON</span>' +
       '<span class="btn" onclick="cmd(\'led=' + k + '&pwm=0\')">OFF</span></span>' +
       '<input type="range" min="0" max="100" step="5" id="r_' + k + '" oninput="draw(\'' + k + '\', +this.value)"' +
       ' onchange="cmd(\'led=' + k + '&pwm=\' + this.value)"></div>';
}
$('leds').innerHTML = h;

function bar(frac) {
  var n = Math.round(Math.max(0, Math.min(1, frac)) * 10);
  return '[' + '█'.repeat(n) + '<span class="dim">' + '█'.repeat(10 - n) + '</span>]';
}
function draw(k, p) {
  $('m_' + k).innerHTML = bar(p / 100) + ' ' + p + '%';
  var d = $('d_' + k);
  d.style.opacity = 0.15 + p / 118;
  d.style.boxShadow = p > 0 ? '0 0 ' + (4 + p / 6) + 'px' : 'none';
}
function build(s) {
  var a = '', d = '';
  for (var n in s.analog) a += '<div class="line"><span>' + n + '</span><span class="val" id="a_' + n + '"></span></div>';
  for (var n in s.inputs) d += '<div class="pin" id="p_' + n + '">' + n + '<b id="v_' + n + '">-</b></div>';
  $('ains').innerHTML = a; $('dins').innerHTML = d || '<span class="note">no digital inputs</span>';
  built = true;
}
function uptime(s) {
  var h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return h + 'h ' + (m < 10 ? '0' : '') + m + 'm ' + (s % 60 < 10 ? '0' : '') + (s % 60) + 's';
}
function spark() {
  var lo = Math.min.apply(null, hist), hi = Math.max.apply(null, hist);
  var mid = (lo + hi) / 2, span = Math.max(hi - lo, 2);
  var pts = [];
  for (var i = 0; i < hist.length; i++)
    pts.push((i * 300 / Math.max(hist.length - 1, 1)).toFixed(1) + ',' + (30 - (hist[i] - mid) / span * 50).toFixed(1));
  $('pl').setAttribute('points', pts.join(' '));
  $('tmin').textContent = lo.toFixed(1); $('tmax').textContent = hi.toFixed(1);
}
function show(s) {
  if (!built) build(s);
  for (var k in s.leds) {
    draw(k, s.leds[k]);
    if (document.activeElement != $('r_' + k)) $('r_' + k).value = s.leds[k];
  }
  for (var n in s.analog) $('a_' + n).innerHTML = bar(s.analog[n] / 3.3) + ' ' + s.analog[n].toFixed(2) + ' V';
  for (var n in s.inputs) {
    $('v_' + n).textContent = s.inputs[n];
    $('p_' + n).className = 'pin' + (s.inputs[n] ? '' : ' lo');
  }
  $('temp').textContent = s.temp.toFixed(1);
  $('temp').className = s.temp > 25 ? 'hot' : '';
  hist.push(s.temp); if (hist.length > 60) hist.shift(); spark();
  $('ctemp').textContent = s.chip_temp == null ? 'n/a' : s.chip_temp.toFixed(1);
  $('vdda').textContent = s.vdda == null ? 'n/a' : s.vdda.toFixed(2);
  $('btn').textContent = s.button ? 'PRESSED' : 'released';
  $('btn').className = s.button ? 'hot' : '';
  $('up').textContent = uptime(s.uptime);
  $('req').textContent = s.requests;
}
function refresh() { fetch('/api/state').then(function (r) { return r.json(); }).then(show).catch(function () {}); }
function cmd(q) { fetch('/api/set?' + q).then(function (r) { return r.json(); }).then(show).catch(function () {}); }

function add(who, t) {
  var d = document.createElement('div'); d.className = 'm ' + who; d.textContent = t;
  log.appendChild(d); log.scrollTop = log.scrollHeight; return d;
}
function ask(t) {
  add('me', t);
  var w = add('bot', '...');
  fetch(AGENT + '/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ message: t }) })
    .then(function (r) { return r.json(); })
    .then(function (d) { w.textContent = d.reply || d.error; refresh(); })
    .catch(function () { w.textContent = 'agent offline. start agent_server.py on the laptop'; });
}
function ping() {
  fetch(AGENT + '/').then(function () { $('ag').textContent = 'online'; $('ag').className = ''; })
    .catch(function () { $('ag').textContent = 'offline'; $('ag').className = 'off'; });
}
$('chatf').onsubmit = function (e) {
  e.preventDefault();
  var t = msg.value.trim(); if (!t) return;
  msg.value = ''; ask(t);
};
refresh(); ping();
setInterval(refresh, 1000);
setInterval(ping, 15000);
</script>
</body>
</html>
""".replace('%AGENT_URL%', AGENT_URL).replace('%BOARD_IP%', BOARD_IP).encode()


def send(conn, status, ctype, body):
    if isinstance(body, str):
        body = body.encode()
    conn.send(('HTTP/1.1 %s\r\nConnection: close\r\nContent-Type: %s\r\n'
               'Access-Control-Allow-Origin: *\r\nContent-Length: %d\r\n\r\n')
              % (status, ctype, len(body)))
    mv = memoryview(body)
    while len(mv):
        n = conn.send(mv)
        mv = mv[n:]


def handle(conn):
    global requests_served
    path, params = parse_request(conn.recv(1024))
    requests_served += 1
    if path != '/api/state':
        print('Request:', path, params)

    if path == '/api/state':
        send(conn, '200 OK', 'application/json', json.dumps(get_state()))
    elif path == '/api/set':
        err = apply_command(params)
        if err:
            send(conn, '400 Bad Request', 'application/json', json.dumps({"error": err}))
        else:
            send(conn, '200 OK', 'application/json', json.dumps(get_state()))
    elif path == '/':
        send(conn, '200 OK', 'text/html', PAGE)
    else:
        send(conn, '404 Not Found', 'text/plain', 'Not found')


def main():
    nic = network.LAN()
    nic.active(True)
    nic.ifconfig((BOARD_IP, '255.255.255.0', '192.168.88.1', '8.8.8.8'))
    time.sleep_ms(500)
    print(nic.ifconfig())

    s = usocket.socket()
    # avoids EADDRINUSE after a soft reboot in Thonny
    s.setsockopt(usocket.SOL_SOCKET, usocket.SO_REUSEADDR, 1)
    try:
        s.bind((BOARD_IP, 80))
    except OSError as e:
        print('Port 80 still busy (%s) - press the RESET button on the board and run again.' % e)
        raise
    s.listen(5)
    print('Web server running on http://%s' % BOARD_IP)

    while True:
        conn, addr = s.accept()
        try:
            handle(conn)
        except Exception as e:
            print('Error:', e)
        finally:
            conn.close()


if __name__ == "__main__":
    main()
