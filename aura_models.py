"""aura_models.py - plug ANY AI model into AURA's presentation and website makers.

Set once in .env (or say "use claude for presentations"):
    AURA_CREATE_MODEL=anthropic:claude-sonnet-5-5        # or openai:gpt-4.1 | gemini:gemini-2.5-pro | openrouter:<any model>
                                                         #    deepseek:deepseek-chat | groq:llama-3.3-70b-versatile | ollama:qwen2.5:3b
    ANTHROPIC_API_KEY=...  OPENAI_API_KEY=...  GEMINI_API_KEY=...  OPENROUTER_API_KEY=...  DEEPSEEK_API_KEY=...
    # any other OpenAI-compatible server:  AURA_CREATE_MODEL=custom:<model>  AURA_CREATE_BASE=https://host/v1  AURA_CREATE_KEY=...
If the chosen model fails (no key, rate limit, offline) AURA silently falls back to her normal brain, so a build never breaks.
"""
import os
import time

import requests

import aura_config as cfg

OPENAI_STYLE = {   # name: (base url, key env var)
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "deepseek": ("https://api.deepseek.com/v1", "DEEPSEEK_API_KEY"),
    "together": ("https://api.together.xyz/v1", "TOGETHER_API_KEY"),
    "mistral": ("https://api.mistral.ai/v1", "MISTRAL_API_KEY"),
    "xai": ("https://api.x.ai/v1", "XAI_API_KEY"),
    "ollama": ("http://127.0.0.1:11434/v1", ""),
}
DEFAULTS = {   # spoken name -> spec
    "claude": "anthropic:claude-sonnet-5-5", "anthropic": "anthropic:claude-sonnet-5-5",
    "gpt": "openai:gpt-4.1", "chatgpt": "openai:gpt-4.1", "openai": "openai:gpt-4.1",
    "gemini": "gemini:gemini-2.5-pro", "google": "gemini:gemini-2.5-pro",
    "deepseek": "deepseek:deepseek-chat", "llama": "groq:llama-3.3-70b-versatile", "groq": "groq:llama-3.3-70b-versatile",
    "grok": "xai:grok-3", "mistral": "mistral:mistral-large-latest", "local": "ollama:qwen2.5:3b", "default": "",
}
KEYVAR = {"anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", **{k: v[1] for k, v in OPENAI_STYLE.items()}, "custom": "AURA_CREATE_KEY"}


def spec():
    return (cfg.load_settings().get("create_model") or os.getenv("AURA_CREATE_MODEL", "")).strip()


def set_spec(name_or_spec):
    s = DEFAULTS.get(name_or_spec.lower().strip(), name_or_spec.strip())
    cfg.save_setting("create_model", s)
    return s


def _split(sp):
    prov, _, model = sp.partition(":")
    return prov.lower(), model


def key_for(prov):
    return os.getenv(KEYVAR.get(prov, ""), "") if KEYVAR.get(prov) else ""


def ready(sp=None):
    sp = sp or spec()
    if not sp:
        return False
    prov, model = _split(sp)
    return bool(model) and (prov == "ollama" or bool(key_for(prov)))


def complete(sp, messages, max_tokens=4000, temperature=0.7, timeout=120):
    """One non-streaming call to any provider; returns the text."""
    prov, model = _split(sp)
    key = key_for(prov)
    system = "\n".join(m["content"] for m in messages if m["role"] == "system")
    turns = [m for m in messages if m["role"] != "system"]
    if prov == "anthropic":
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=timeout,
                          headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                          json={"model": model, "max_tokens": max_tokens, "temperature": temperature, "system": system, "messages": turns})
        r.raise_for_status()
        return "".join(b.get("text", "") for b in r.json().get("content", []))
    if prov == "gemini":
        body = {"contents": [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}] } for m in turns],
                "generationConfig": {"maxOutputTokens": max_tokens, "temperature": temperature}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        r = requests.post("https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % model, timeout=timeout,
                          headers={"x-goog-api-key": key, "content-type": "application/json"}, json=body)
        r.raise_for_status()
        return "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"])
    base = os.getenv("AURA_CREATE_BASE", "").rstrip("/") if prov == "custom" else OPENAI_STYLE.get(prov, ("", ""))[0]
    if not base:
        raise RuntimeError("unknown model provider: " + prov)
    r = requests.post(base + "/chat/completions", timeout=timeout, headers={"Authorization": "Bearer " + (key or "none")},
                      json={"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature})
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"] or ""


class Creator:
    """Looks like the brain for the makers: .stream(msgs, num_predict) yields ("text", chunk). Uses the chosen model, else the brain."""

    def __init__(self, brain):
        self.brain, self.sp, self.used = brain, spec(), None

    def stream(self, msgs, num_predict=3000, **kw):
        if ready(self.sp):
            try:
                t0 = time.time()
                text = complete(self.sp, msgs, max_tokens=max(num_predict, 3000))
                self.used = self.sp
                print("create model %s answered in %.1fs" % (self.sp, time.time() - t0))
                yield ("text", text)
                return
            except Exception as e:
                print("create model %s failed (%s) - using the built-in brain" % (self.sp, repr(e)[:90]))
        elif self.sp:
            print("create model %s has no API key set (%s) - using the built-in brain" % (self.sp, KEYVAR.get(_split(self.sp)[0], "?")))
        self.used = None
        for ev in self.brain.stream(msgs, num_predict=num_predict, **kw):
            yield ev

    def strong(self):
        """True when the model is big enough to write a whole website by itself."""
        if ready(self.sp):
            return True
        return bool(cfg.CLOUD_KEY) and "8b" not in cfg.CLOUD_MODEL.lower()

    def __getattr__(self, k):
        return getattr(self.brain, k)


def wrap(brain):
    return brain if isinstance(brain, Creator) else Creator(brain)
