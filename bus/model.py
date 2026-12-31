"""Talking to a language model.

Anything that speaks the common "chat completions" format works: a small free model on your own
computer, or a paid service. Without one, the assistant still answers most questions by itself.
"""

import asyncio
import json
import os
import re

import httpx


class ModelError(Exception):
    """The model couldn't help, so the answer has to come from somewhere else."""


class Model:
    def __init__(self, url: str, name: str, key: str = "", patience: float = 40) -> None:
        self.url, self.name = url.rstrip("/"), name
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        self.client = httpx.AsyncClient(timeout=patience, headers=headers)
        self.turns = asyncio.Semaphore(2)  # more at once only makes everyone wait longer
        self.used = {"calls": 0, "in": 0, "out": 0, "failed": 0}

    @classmethod
    def from_settings(cls) -> "Model | None":
        url, name = os.environ.get("BUS_MODEL_URL"), os.environ.get("BUS_MODEL")
        return cls(url, name, os.environ.get("BUS_MODEL_KEY", "")) if url and name else None

    async def say(self, system: str, user: str, shape: dict | None = None, limit=220) -> str:
        body = {
            "model": self.name,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
            "max_tokens": limit,
        }
        if shape:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "plan", "schema": shape, "strict": True},
            }
        self.used["calls"] += 1
        try:
            async with self.turns:
                reply = await self.client.post(f"{self.url}/chat/completions", json=body)
            reply.raise_for_status()
            data = reply.json()
            text = data["choices"][0]["message"]["content"] or ""
        except (httpx.HTTPError, json.JSONDecodeError, KeyError, IndexError, TypeError) as error:
            self.used["failed"] += 1
            raise ModelError(type(error).__name__) from error
        used = data.get("usage") or {}
        self.used["in"] += used.get("prompt_tokens") or 0
        self.used["out"] += used.get("completion_tokens") or 0
        # Some small models think out loud first.
        return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()

    async def close(self) -> None:
        await self.client.aclose()
