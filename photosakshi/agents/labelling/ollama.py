"""Transport and structured responses for the local Ollama service."""

import json
from urllib.request import build_opener, ProxyHandler, Request

from ...configuration.defaults import load_defaults
from ...identity import dump
from ..evidence.rules import FIELDS
from .prompts import TOOL_SCHEMA


class Ollama:
    def __init__(self, settings=None):
        self.settings = settings or load_defaults()["ollama"]
        self.opener = build_opener(ProxyHandler({}))
        self.active_model = None

    def request(self, endpoint, payload=None, timeout=None):
        request = Request(
            f"http://127.0.0.1:11434/api/{endpoint}",
            data=dump(payload).encode() if payload is not None else None,
            headers={"Content-Type": "application/json"},
        )
        with self.opener.open(request, timeout=timeout or self.settings["timeout_seconds"]) as response:
            return json.load(response)

    def models(self):
        entries = self.request("tags", timeout=3).get("models", [])
        return {entry["name"]: entry.get("digest", entry["name"]) for entry in entries
                if not entry["name"].endswith("-cloud")}

    def options(self):
        return {"temperature": 0, "seed": 17,
                "num_predict": self.settings["max_output_tokens"],
                "num_ctx": self.settings["context_tokens"]}

    def chat(self, model, messages, tools=None, format_schema=None):
        if self.active_model and self.active_model != model:
            self.request("generate", {"model": self.active_model, "keep_alive": 0, "stream": False})
        payload = {"model": model, "messages": messages, "stream": False,
                   "keep_alive": self.settings["keep_alive_seconds"], "options": self.options()}
        if "gpt-oss" in model:
            payload["think"] = "low"
        if tools:
            payload["tools"] = tools
        if format_schema:
            payload["format"] = format_schema
        self.active_model = model
        return self.request("chat", payload)["message"]

    def finish(self, model, messages, places, offered_ids):
        schema = TOOL_SCHEMA[-1]["function"]["parameters"]
        properties = {
            field: {"enum": [None, *sorted(
                place for place, details in places.items()
                if (details["type"] == "trek") == (field == "trek")
            )]}
            for field in FIELDS
        }
        properties["evidence_ids"] = (
            {"type": "array", "maxItems": min(8, len(offered_ids)), "items": {"enum": offered_ids}}
            if offered_ids else {"type": "array", "maxItems": 0}
        )
        result = self.chat(model, [*messages, {
            "role": "user",
            "content": ("Submit your decision now as a JSON object. Provide the three label fields "
                        "and the evidence_ids array. Use null for unsupported fields."),
        }], format_schema={**schema, "properties": properties})
        return {"role": "assistant", "tool_calls": [{
            "function": {"name": "submit", "arguments": json.loads(result["content"])},
        }]}
