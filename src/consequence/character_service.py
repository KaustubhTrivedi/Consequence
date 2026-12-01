"""Character service: plays a Character in a Conversation through the LLM. It never writes world state.

For every exchange it rebuilds the prompt server-side from the Character's persona, its Scenario-written
briefing of the Timeline's current world, and the Transcript so far, so the browser sends only the new
line. A Character sees nothing of the world beyond its briefing. The engine appends the exchange to the
Transcript, an annotation only, once the reply is in.
"""

from dataclasses import dataclass

from consequence.engine import ConversationClosed, Engine, TranscriptLine
from consequence.llm import ChatMessage, LLMProvider
from consequence.scenario import PARTICIPANT
from consequence.translator import MAX_INPUT_CHARS

# Longest line the Participant may say in one exchange.
MAX_LINE_CHARS = MAX_INPUT_CHARS
# What the transcript records when the model says nothing aloud.
SILENCE = "…"

SYSTEM_PROMPT = """You are {name}, a character in an interactive simulation, on a phone call with the \
participant. Stay in character and answer as {name} would say it aloud: one to three short sentences, \
no stage directions or narration. You know only what is written below, and talking changes nothing by \
itself. Never invent facts beyond it.

Who you are:
{persona}

What you know right now:
{briefing}"""


@dataclass(frozen=True)
class Reply:
    text: str
    # Whether the Conversation ended with this exchange. Always False until Characters can end a call.
    ended: bool = False


class CharacterService:
    def __init__(self, provider: LLMProvider) -> None:
        self._provider = provider

    def say(self, engine: Engine, conversation_id: str, text: str) -> Reply:
        """The Participant says `text`; the Character replies, and both lines join the Transcript.

        Raises ConversationClosed for a closed Conversation and ProviderUnavailable if the LLM is,
        in which case nothing is recorded.
        """
        line = text.strip()
        if not line or len(line) > MAX_LINE_CHARS:
            raise ValueError(f"a line must be 1 to {MAX_LINE_CHARS} characters")
        conversation = engine.conversation(conversation_id)
        if conversation.status != "open":
            raise ConversationClosed(f"conversation {conversation_id} is {conversation.status}")
        character = next(c for c in engine.scenario.characters if c.entity == conversation.character)
        system = SYSTEM_PROMPT.format(
            name=character.name,
            persona=character.persona or "(no persona)",
            briefing=engine.character_briefing(conversation.timeline_id, character.entity) or "(nothing)",
        )
        messages = [
            ChatMessage("user" if x.speaker == PARTICIPANT else "assistant", x.text) for x in conversation.transcript
        ]
        # No tools in this slice: a Character only talks.
        reply = self._provider.converse(system, [*messages, ChatMessage("user", line)], [])
        spoken = reply.text.strip() or SILENCE
        engine.append_exchange(
            conversation_id, [TranscriptLine(PARTICIPANT, line), TranscriptLine(character.entity, spoken)]
        )
        return Reply(spoken)
