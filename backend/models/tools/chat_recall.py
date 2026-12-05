"""Tool-argument models: chat recall and the chat-placement tools."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from models.tools.common import ToolApply


class ToolSearchMyChats(BaseModel):
    """`search_my_chats` body — two named modes, exactly one per call.

    `query` searches the caller's other chats of the project; `message_id` (a hit's
    id) reads the turns around it, paged within an over-budget message by `offset`.
    """

    query: str | None = Field(default=None, min_length=1, max_length=500)
    message_id: str | None = Field(default=None, min_length=1)
    offset: int = Field(default=0, ge=0)
    scope: Literal["project", "siblings", "subtree"] = "project"
    under_document_id: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _exactly_one_mode(self) -> "ToolSearchMyChats":
        if (self.query is None) == (self.message_id is None):
            raise ValueError("pass exactly one of `query` (search) or `message_id` (read)")
        # WHY model_fields_set, not the value: `scope` has a default, so a value
        # check would refuse every window read.
        if self.message_id is not None and {"scope", "under_document_id"} & self.model_fields_set:
            raise ValueError("`scope` / `under_document_id` apply to `query` only")
        if (self.scope == "subtree") != (self.under_document_id is not None):
            raise ValueError("`under_document_id` is required with scope=subtree, and only there")
        return self


class ToolListMyChats(BaseModel):
    """`list_my_chats` body — the caller's visible chats of the key's project,
    paged. Same visible-session predicate as `search_my_chats`; a hidden
    (`unindexed`) chat is invisible here too."""

    under_document_id: str | None = Field(default=None, min_length=1)
    title_contains: str | None = Field(default=None, min_length=1, max_length=200)
    # None ⇒ the handler picks: CHAT_LIST_TOPICS_LIMIT with `with_topics`, else 50.
    limit: int | None = Field(default=None, ge=1, le=100)
    offset: int = Field(default=0, ge=0)
    with_topics: bool = False


class ToolExportChat(BaseModel):
    """`export_chat` body — one visible chat, whole, as a JSON file in the
    caller's sandbox workspace. `chat_id` omitted ⇒ the caller's CURRENT
    session; the target set is read_my_chat's own."""

    chat_id: str | None = Field(default=None, min_length=1)


class ToolCloseTopic(BaseModel):
    """`close_topic` body — one open topic of the caller's visible chats: the chat,
    the topic's first message, and its title where several topics start there.
    The labeller's own outcomes say how it was settled (`done`) or that it is no
    longer relevant (`rejected`)."""

    chat_id: str = Field(min_length=1)
    message_id: str = Field(min_length=1)
    title: str | None = None
    outcome: Literal["done", "rejected"]


class ToolOpenTopic(BaseModel):
    """`open_topic` body — a topic of THIS conversation the user left open (`open`)
    or put off (`postponed`): the user message that said so, a short title, and the
    user's words copied from that message."""

    message_id: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=120)
    quote: str = Field(min_length=1, max_length=120)
    outcome: Literal["open", "postponed"] = "open"


class ToolListOpenTopics(BaseModel):
    """`list_open_topics` body — `all` lifts the «Left open» limit and window."""

    all: bool = False


class ToolReadMyChat(BaseModel):
    """`read_my_chat` body — one visible chat from its first turn, in pages of
    whole turns. A message cut by the page budget is finished through
    `search_my_chats` (`message_id` + `offset`), never by counting characters.

    `chat_id` omitted ⇒ the caller's CURRENT session — the fallback read for
    messages the prompt no longer carries (chats started before the image
    marker, compacted history). Only the OMISSION opens it: an explicit
    `chat_id` inside the calling conversation keeps today's 404 (sibling
    branches are not addressable).
    """

    chat_id: str | None = Field(default=None, min_length=1)
    from_turn: int = Field(default=0, ge=0)
    topics_only: bool = False


class ToolViewChatImage(BaseModel):
    """`view_chat_image` body — one image attached to a message of the caller's
    visible other chats. `message_id` comes from a served `images: N` marker
    (`read_my_chat` or a window read of `search_my_chats`); `index` is the
    image's 0-based position among that message's images."""

    message_id: str = Field(min_length=1)
    index: int = Field(ge=0)



class ToolMoveChat(BaseModel):
    """move_chat body — move a chat under another document, or to project level.

    # ARCH: the surface over the PATCH path's own command
    # (chat_sessions.update.update_session_command): the write, the target
    # check and the live frame are ONE implementation, shared with the human
    # header picker. `chat_id` omitted = the calling chat; given = any of the
    # caller's own chats of this project (a note is refused 400 like on PATCH).
    # `document_id` is REQUIRED and nullable: null = project level, and the
    # model has to say so — the project's index document is a real parent.
    """

    chat_id: str | None = None
    document_id: str | None
    apply: ToolApply = ToolApply.confirm


class ToolSetChatPersona(BaseModel):
    """set_chat_persona body — the persona a chat of the caller runs under.

    # ARCH: the surface over the PATCH path's own command
    # (chat_sessions.update.update_session_command), like move_chat: the write
    # and the conversation-wide memory re-bind are ONE implementation with the
    # persona picker. `chat_id` omitted = the calling chat. `persona_id` is
    # REQUIRED and nullable: null = Default, and the model has to say so.
    """

    chat_id: str | None = Field(default=None, min_length=1)
    persona_id: str | None
    apply: ToolApply = ToolApply.confirm
