"""Tiny discrete-time interpreter for the ESPHome scripts in this repo (LAB-531).

There is no ESPHome simulator for this board, so this runs the real YAML:
scripts, switch on_turn_on/on_turn_off handlers and the C++ lambdas (translated
to Python). It covers only the subset the relay handoff uses: lambda, if,
wait_until (with timeout), delay, switch.turn_on/off, script.execute/stop.
A lambda it cannot translate raises, so a test never silently skips logic.

Semantics follow ESPHome: scripts are `mode: restart`, switch triggers fire only
on a state change, and a gpio switch publishes its new state synchronously.
"""

import re

import yaml

TICK = 0.1  # seconds


class Unsupported(Exception):
    pass


# ---------------------------------------------------------------- C -> Python

def _strip_logs(src):
    src = re.sub(r"//[^\n]*", "", src)
    out, i = [], 0
    while True:
        m = re.search(r"\bESP_LOG[A-Z]+\s*\(", src[i:])
        if not m:
            out.append(src[i:])
            break
        start = i + m.start()
        out.append(src[i:start])
        j, depth = i + m.end(), 1
        while depth:
            c = src[j]
            if c == '"':
                j = src.index('"', j + 1)
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            j += 1
        assert src[j:].lstrip().startswith(";"), src[start:j + 5]
        i = src.index(";", j) + 1
    return "".join(out)


def _expr(e):
    e = e.strip()
    e = re.sub(r"\((?:unsigned long|int|float|bool)\)", "", e)
    e = re.sub(r"id\((\w+)\)\.is_running\(\)", r'R("\1")', e)
    e = re.sub(r"id\((\w+)\)\.execute\(\)", r'EXEC("\1")', e)
    e = re.sub(r"id\((\w+)\)\.turn_on\(\)", r'ON("\1")', e)
    e = re.sub(r"id\((\w+)\)\.turn_off\(\)", r'OFF("\1")', e)
    e = re.sub(r"id\(\w+\)\.fan_mode\.has_value\(\)", "False", e)
    e = re.sub(r"id\(\w+\)\.fan_mode\.value\(\)", "None", e)
    e = re.sub(r"id\(smart_thermostat\)\.action", 'G["__action"]', e)
    e = re.sub(r"id\((\w+)\)\.state", r'S("\1")', e)
    e = re.sub(r"id\((\w+)\)", r'G["\1"]', e)
    e = re.sub(r"climate::CLIMATE_(?:ACTION_)?(\w+)", r'"\1"', e)
    e = e.replace("millis()", "now_ms()")
    e = re.sub(r"\b(\d+)(?:UL|U|L)\b", r"\1", e)
    e = e.replace("&&", " and ").replace("||", " or ")
    e = re.sub(r"!(?!=)", " not ", e)
    e = re.sub(r"\btrue\b", "True", e)
    e = re.sub(r"\bfalse\b", "False", e)
    if re.search(r"[?{};]|::|->", e):
        raise Unsupported(e)
    return "(" + " ".join(e.split()) + ")"


def c_to_py(src):
    """Translate a lambda body into the source of a Python function `f()`."""
    src = _strip_logs(src)
    # One token per statement or brace.
    toks, buf, depth = [], "", 0
    for c in src:
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        if depth == 0 and c in ";{}":
            if buf.strip():
                toks.append(buf.strip())
            if c != ";":
                toks.append(c)
            buf = ""
        else:
            buf += c
    if buf.strip():
        toks.append(buf.strip())
    lines, ind = ["def f():"], 1
    pad = lambda: "    " * ind
    i = 0
    while i < len(toks):
        t = toks[i]
        if t == "{":
            ind += 1
        elif t == "}":
            ind -= 1
        else:
            m = re.match(r"(else\s+)?if\s*\((.*)\)\s*(.*)$", t, re.S)
            if m:
                kw = "elif" if m.group(1) else "if"
                lines.append(f"{pad()}{kw} {_expr(m.group(2))}:")
                if m.group(3):  # single-statement body: `if (c) return x;`
                    lines.append(f"{pad()}    {_stmt(m.group(3))}")
            elif t == "else":
                lines.append(f"{pad()}else:")
            else:
                lines.append(f"{pad()}{_stmt(t)}")
        i += 1
    lines.append("    return None")
    # Empty blocks (log-only branches) need a body.
    fixed = []
    for n, ln in enumerate(lines):
        fixed.append(ln)
        if ln.rstrip().endswith(":"):
            here = len(ln) - len(ln.lstrip())
            nxt = lines[n + 1] if n + 1 < len(lines) else ""
            if len(nxt) - len(nxt.lstrip()) <= here:
                fixed.append(" " * (here + 4) + "pass")
    return "\n".join(fixed)


def _stmt(t):
    t = t.strip()
    if t.startswith("return"):
        rest = t[len("return"):].strip()
        return "return " + (_expr(rest) if rest else "None")
    m = re.match(r"(?:unsigned long|int|bool|float|auto)\s+(\w+)\s*=\s*(.*)$", t, re.S)
    if m:
        return f"{m.group(1)} = {_expr(m.group(2))}"
    m = re.match(r"id\((\w+)\)\s*=\s*(.*)$", t, re.S)
    if m:
        return f'G["{m.group(1)}"] = {_expr(m.group(2))}'
    m = re.match(r"(\w+)\s*=(?!=)\s*(.*)$", t, re.S)
    if m:
        return f"{m.group(1)} = {_expr(m.group(2))}"
    return _expr(t)


# ---------------------------------------------------------------- simulator

def _dur(v, sim):
    if isinstance(v, (int, float)):
        return v / 1000.0
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(ms|s|min|h)", str(v).strip())
    if m:
        return float(m.group(1)) * {"ms": 0.001, "s": 1, "min": 60, "h": 3600}[m.group(2)]
    return sim.lam(str(v))() / 1000.0


class Sim:
    def __init__(self, scripts, switches, numbers=None, globals_=None):
        self.scripts = {s["id"]: s for s in scripts}
        self.switches = {s["id"]: s for s in switches if "id" in s}
        self.t = 3600.0  # millis() == 0 means "never" in the firmware
        self.state = {k: False for k in self.switches}
        self.numbers = dict(numbers or {})
        self.G = {"__action": "IDLE"}
        self.G.update(globals_ or {})
        self.running = {}  # script id -> generator
        self.log = []  # (t, relay, on, writer, scripts running at the write)
        self._cache = {}
        self._writer = None

    # environment for lambdas
    def now_ms(self):
        return int(round(self.t * 1000))

    def S(self, name):
        if name in self.state:
            return self.state[name]
        if name in self.numbers:
            return self.numbers[name]
        return self.G.get(name, 0)

    def lam(self, src):
        if src not in self._cache:
            code = c_to_py(src)
            env = {"G": self.G, "S": self.S, "R": lambda n: n in self.running,
                   "EXEC": self.execute, "ON": lambda n: self.switch(n, True),
                   "OFF": lambda n: self.switch(n, False), "now_ms": self.now_ms}
            exec(code, env)
            self._cache[src] = env["f"]
        return self._cache[src]

    def cond(self, c):
        if isinstance(c, dict) and "lambda" in c:
            return bool(self.lam(c["lambda"])())
        if isinstance(c, dict) and "condition" in c:
            return self.cond(c["condition"])
        raise Unsupported(repr(c))

    # actions
    def switch(self, name, on):
        self.log.append((round(self.t, 3), name, on, self._writer, frozenset(self.running)))
        if self.state.get(name) == on:
            return
        self.state[name] = on
        handler = self.switches.get(name, {}).get("on_turn_on" if on else "on_turn_off")
        if handler:
            gen = self._run(handler, self._writer)
            for _ in gen:
                raise Unsupported(f"{name} handler blocks")

    def execute(self, sid):
        if sid not in self.scripts:
            return  # humidifier/LED helpers are outside the handoff
        self.running.pop(sid, None)
        gen = self._run(self.scripts[sid]["then"], sid)
        self.running[sid] = gen
        self._step(sid)

    def stop(self, sid):
        self.running.pop(sid, None)

    def _step(self, sid):
        gen = self.running.get(sid)
        if gen is None:
            return
        try:
            next(gen)
        except StopIteration:
            if self.running.get(sid) is gen:
                del self.running[sid]

    def _run(self, actions, who):
        for a in actions or []:
            (k, v), = a.items()
            self._writer = who
            if k == "lambda":
                self.lam(v)()
            elif k in ("switch.turn_on", "switch.turn_off"):
                self.switch(v if isinstance(v, str) else v["id"], k.endswith("on"))
            elif k == "script.execute":
                self.execute(v if isinstance(v, str) else v["id"])
            elif k == "script.stop":
                self.stop(v if isinstance(v, str) else v["id"])
            elif k == "if":
                branch = "then" if self.cond(v["condition"]) else "else"
                yield from self._run(v.get(branch), who)
            elif k == "delay":
                end = self.t + _dur(v, self)
                while self.t < end - 1e-9:
                    yield
            elif k == "wait_until":
                c = v.get("condition", v) if isinstance(v, dict) else v
                end = self.t + _dur(v["timeout"], self) if isinstance(v, dict) and "timeout" in v else None
                while not self.cond(c if "lambda" in c else {"condition": c}):
                    if end is not None and self.t >= end - 1e-9:
                        break
                    yield
            else:
                raise Unsupported(k)
            self._writer = who

    def trigger(self, actions, who):
        """Run an automation (e.g. a climate action) that must not block."""
        for _ in self._run(actions, who):
            raise Unsupported(f"{who} blocks")

    def advance(self, seconds):
        end = self.t + seconds
        while self.t < end - 1e-9:
            self.t = round(self.t + TICK, 3)
            for sid in list(self.running):
                self._step(sid)

    # helpers for tests
    def writes(self, relay, on, writer=None):
        return [t for (t, r, o, w, _) in self.log if r == relay and o == on and (writer is None or w == writer)]

    def writes_during(self, script, exempt=()):
        """Relay writes made while `script` was running, by any writer not in `exempt`."""
        return [(t, r, o, w) for (t, r, o, w, run) in self.log if script in run and w not in exempt]


def load_sim(root, numbers=None, globals_=None):
    import os

    class L(yaml.SafeLoader):
        pass

    L.add_multi_constructor("!", lambda l, s, n: l.construct_scalar(n) if isinstance(n, yaml.ScalarNode)
                            else l.construct_sequence(n) if isinstance(n, yaml.SequenceNode)
                            else l.construct_mapping(n))
    def ld(f):
        with open(os.path.join(root, f)) as fh:
            return yaml.load(fh, Loader=L)

    lit = {"true": True, "false": False}
    # ${name} initial values come from the substitutions in main.yaml.
    subs = {}
    main = os.path.join(root, "..", "main.yaml")
    if os.path.exists(main):
        with open(main) as fh:
            subs = {k: str(v) for k, v in (yaml.load(fh, Loader=L).get("substitutions") or {}).items()}

    def sub(v):
        return re.sub(r"\$\{(\w+)\}", lambda m: subs[m.group(1)], v)

    g = {}
    for item in ld("globals.yaml")["globals"]:
        v = sub(str(item.get("initial_value", "0")).strip())
        g[item["id"]] = lit.get(v, float(v) if re.fullmatch(r"-?[\d.]+", v) else v)
    n = {}
    for item in ld("numbers.yaml")["number"]:
        if "id" in item and "initial_value" in item:
            try:
                n[item["id"]] = float(item["initial_value"])
            except ValueError:  # ${substitution}: tests pass what they need
                pass
    g.update(globals_ or {})
    n.update(numbers or {})
    sim = Sim(ld("scripts.yaml")["script"], ld("switches.yaml")["switch"], n, g)
    sim.climate = ld("climate.yaml")["climate"][0]
    return sim
