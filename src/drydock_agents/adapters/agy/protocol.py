import json
from collections.abc import Callable
from uuid import UUID


def encode_input(prompt: str) -> str:
    return json.dumps({"event": "user", "message": {"content": prompt}}) + "\n"


def decode_event(line: bytes) -> dict | None:
    try:
        event = json.loads(line)
    except ValueError, UnicodeError:
        return None
    return (
        event
        if isinstance(event, dict) and isinstance(event.get("event"), str)
        else None
    )


def conversation_id(value: object) -> str | None:
    if isinstance(value, str):
        try:
            if str(UUID(value)) == value.lower():
                return value.lower()
        except ValueError:
            pass
    return None


def confirm_conversation(session_id: str) -> Callable[[bytes], bool]:
    def accept(first_line: bytes) -> bool:
        # agy can fall back to a fresh session on an unknown --conversation.
        # Wait for native confirmation before sending a prompt with side effects.
        event = decode_event(first_line)
        return bool(
            event
            and event["event"] == "init"
            and conversation_id(event.get("conversation_id")) == session_id
        )

    return accept
