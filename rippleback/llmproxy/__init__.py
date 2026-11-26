"""OpenAI-compatible LLM proxy with spend caps and the context-hygiene check (W18).

Holds the provider keys so agent containers hold none, logs every prompt and response
content-addressed, and checks that every content span of a prompt matches a payload the gateway
delivered to that task (assumption A2).
"""

__all__: list[str] = []
