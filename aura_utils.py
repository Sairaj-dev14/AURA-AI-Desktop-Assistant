"""aura_utils.py - small pure helpers (no OS access, fully unit-testable)."""
import ast
import operator
import re

_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
         "seventy": 70, "eighty": 80, "ninety": 90}
_NUM_WORDS = set(_UNITS) | set(_TENS) | {"hundred", "thousand"}


def words_to_int(s):
    """'twenty five' -> 25, 'two thousand five' -> 2005, '40' -> 40, else None."""
    s = s.strip().lower().replace("-", " ")
    if s.isdigit():
        return int(s)
    total = cur = 0
    seen = False
    for w in s.split():
        if w in _UNITS:
            cur += _UNITS[w]
        elif w in _TENS:
            cur += _TENS[w]
        elif w == "hundred":
            cur = max(cur, 1) * 100
        elif w == "thousand":
            total += max(cur, 1) * 1000
            cur = 0
        else:
            return None
        seen = True
    return total + cur if seen else None


def replace_number_words(text):
    """'volume to forty five percent' -> 'volume to 45 percent'."""
    out, run = [], []

    def flush():
        if run:
            n = words_to_int(" ".join(run))
            out.append(str(n) if n is not None else " ".join(run))
            run.clear()

    for tok in text.split():
        w = tok.lower().strip(",.")
        if w in _NUM_WORDS:
            run.append(w)
        else:
            flush()
            out.append(tok)
    flush()
    return " ".join(out)


def parse_duration(text):
    """'1 hour 30 minutes' / 'half an hour' / 'ninety seconds' -> seconds (int) or None."""
    t = replace_number_words(text.lower())
    t = re.sub(r"\bhalf an? hour\b", "30 minutes", t)
    t = re.sub(r"\ban? (hour|minute|min|second|sec)\b", r"1 \1", t)
    total, found = 0, False
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", t):
        n = float(num)
        u = unit[0]
        total += n * (3600 if u == "h" else 60 if u == "m" else 1)
        found = True
    if not found and re.fullmatch(r"\d+", t.strip()):
        return None
    return int(total) if found and total > 0 else None


# ---------------------------------------------------------------- spoken arithmetic
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod,
        ast.FloorDiv: operator.floordiv, ast.USub: operator.neg, ast.UAdd: operator.pos}


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        a, b = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and (abs(b) > 100 or abs(a) > 1e6):
            raise ValueError("too big")
        return _OPS[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    raise ValueError("unsupported")


def spoken_math(text):
    """'12 times 8' -> '96', '15 percent of 200' -> '30'. None when it isn't arithmetic.
    LLMs are unreliable at arithmetic and slow; this answers instantly and exactly."""
    t = replace_number_words(text.lower())
    n = r"(\d+(?:\.\d+)?)"
    t = re.sub(n + r"\s*(?:percent|%) of " + n, r"(\1/100*\2)", t)
    t = re.sub(r"square root of " + n, r"(\1**0.5)", t)
    t = re.sub(n + r" squared", r"(\1**2)", t)
    t = re.sub(n + r" cubed", r"(\1**3)", t)
    for pat, rep in ((r"\bplus\b", "+"), (r"\bminus\b", "-"),
                     (r"\b(?:times|multiplied by|into)\b", "*"), (r"\bx\b", "*"),
                     (r"\b(?:divided by|over)\b", "/"),
                     (r"\bto the power(?: of)?\b", "**"), (r"\^", "**"),
                     (r"\bmod(?:ulo)?\b", "%")):
        t = re.sub(pat, rep, t)
    t = t.strip(" ?.")
    if not re.fullmatch(r"[\d\s+\-*/().%]+", t) or not re.search(r"\d", t):
        return None
    if not re.search(r"[+\-*/%]", t.replace("(", "").replace(")", "")):
        return None
    try:
        v = _eval(ast.parse(t, mode="eval"))
    except Exception:
        return None
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            return None
        v = int(v) if v.is_integer() else round(v, 4)
    return str(v)


# ---------------------------------------------------------------- speech text helpers
_MD = re.compile(r"[*_`#>]+")
_URL = re.compile(r"https?://\S+")


def clean_for_speech(t):
    t = _URL.sub("link", t)
    t = _MD.sub("", t)
    t = t.replace("°C", " degrees Celsius").replace("°F", " degrees Fahrenheit")
    t = re.sub(r"[^\w\s\u0900-\u097F.,!?;:'\-%$/()+&@₹]", " ", t)       # drops emoji / symbols SAPI would spell out (keeps Devanagari)
    t = re.sub(r"\bAURA\b", "Aura", t)
    return re.sub(r"\s+", " ", t).strip()


class SentenceChunker:
    """Turns a token stream into speakable chunks. The first chunk is released
    early (short sentence or a clause break) so AURA starts talking sooner."""
    _END = re.compile(r"(?:[.!?\u0964]+[\"')\]]*\s)|\n+")
    _CLAUSE = re.compile(r"[,;:]\s")

    def __init__(self, first_min=10, min_len=28):
        self.buf, self.first = "", True
        self.first_min, self.min_len = first_min, min_len

    def feed(self, delta):
        self.buf += delta
        out = []
        while True:
            need = self.first_min if self.first else self.min_len
            cut = next((m.end() for m in self._END.finditer(self.buf) if m.end() >= need), None)
            if cut is None and self.first and len(self.buf) >= 26:
                cut = next((m.end() for m in self._CLAUSE.finditer(self.buf) if m.end() >= 14), None)
            if cut is None:
                break
            out.append(self.buf[:cut].strip())
            self.buf = self.buf[cut:]
            self.first = False
        return [o for o in out if o]

    def flush(self):
        rest, self.buf = self.buf.strip(), ""
        return [rest] if rest else []
