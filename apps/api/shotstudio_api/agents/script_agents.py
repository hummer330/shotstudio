"""Multi-agent script generation pipeline built on LangGraph.

Topology: writer agent -> critic agent -> (revise loop, max 2) -> done.
The provider implements the same ScriptProvider protocol as the deterministic
TemplateScriptProvider and returns the same machine-readable script structure,
so workflow, persistence, and eval code stay unchanged.
"""

from typing import Any, Literal, TypedDict

from langchain_anthropic import ChatAnthropic
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from shotstudio_api.config import get_settings
from shotstudio_api.models import Brief, Concept

MAX_REVISIONS = 2


class SceneDraft(BaseModel):
    sequence: int
    beat: str = Field(description="One of: hook, problem, payoff, cta, or another story beat")
    caption: str = Field(description="On-screen caption text for this scene, short and punchy")
    voiceover: str = Field(
        description=(
            "Spoken narration line for this scene, natural and conversational; "
            "distinct from the on-screen caption"
        )
    )
    visual_direction: str = Field(description="What the camera shows and how it feels")
    duration_seconds: int = Field(ge=1, le=30)


class ScriptDraft(BaseModel):
    hook: str = Field(description="Opening line that stops the scroll")
    cta: str = Field(description="Single direct call to action")
    scenes: list[SceneDraft] = Field(min_length=3, max_length=8)


class Critique(BaseModel):
    approved: bool = Field(description="True only if the script fully serves the brief")
    issues: list[str] = Field(description="Concrete problems to fix; empty when approved")


class ScriptGraphState(TypedDict):
    brief_summary: str
    concept_body: str
    draft: dict[str, Any] | None
    issues: list[str]
    revisions: int


def build_llm(model: str, max_tokens: int) -> ChatAnthropic:
    settings = get_settings()
    kwargs: dict[str, Any] = {"model": model, "max_tokens": max_tokens}
    if settings.anthropic_api_key:
        kwargs["api_key"] = settings.anthropic_api_key
    return ChatAnthropic(**kwargs)


def build_writer(model: str) -> Any:
    return build_llm(model, max_tokens=4096).with_structured_output(ScriptDraft)


def build_critic(model: str) -> Any:
    return build_llm(model, max_tokens=1024).with_structured_output(Critique)


def build_script_graph(writer_model: str, critic_model: str):
    writer = build_writer(writer_model)
    critic = build_critic(critic_model)

    def write_script(state: ScriptGraphState) -> dict[str, Any]:
        revision_note = ""
        if state["draft"] is not None and state["issues"]:
            issue_list = "\n".join(f"- {issue}" for issue in state["issues"])
            revision_note = (
                "\n\nYour previous draft was rejected by the reviewer. "
                f"Fix these issues:\n{issue_list}"
            )

        draft = writer.invoke(
            "You are a short-form video scriptwriter. Write a vertical (9:16) "
            "script with both on-screen captions and spoken voiceover narration. "
            "Every scene needs an on-screen caption, a voiceover line (the "
            "spoken narration for that scene — natural, conversational, and "
            "distinct from the caption, which stays short and punchy), and a "
            "concrete visual direction.\n\n"
            "Name the actual product from the brief's offer by name — never "
            "generic wording like \"the product\". Solution, payoff, and CTA "
            "scenes must visually demonstrate HOW the product works and its "
            "concrete, visible benefit (e.g. a water tank filling with "
            "extracted water, a humidity display dropping from 80% to 50%) — "
            "not vague lifestyle shots.\n\n"
            f"Brief:\n{state['brief_summary']}\n\n"
            f"Approved creative concept:\n{state['concept_body']}"
            f"{revision_note}"
        )
        return {"draft": draft.model_dump(), "revisions": state["revisions"] + 1}

    def critique_script(state: ScriptGraphState) -> dict[str, Any]:
        critique = critic.invoke(
            "You are a demanding creative director reviewing a short-form video "
            "script against its brief. Reject scripts that ignore the audience, "
            "bury the hook, lack a clear CTA, or have scenes that cannot be shot "
            "as described.\n\n"
            f"Brief:\n{state['brief_summary']}\n\n"
            f"Script draft:\n{state['draft']}"
        )
        return {"issues": [] if critique.approved else critique.issues}

    def should_revise(state: ScriptGraphState) -> Literal["write_script", END]:
        if state["issues"] and state["revisions"] <= MAX_REVISIONS:
            return "write_script"
        return END

    builder = StateGraph(ScriptGraphState)
    builder.add_node("write_script", write_script)
    builder.add_node("critique_script", critique_script)
    builder.add_edge(START, "write_script")
    builder.add_edge("write_script", "critique_script")
    builder.add_conditional_edges("critique_script", should_revise, ["write_script", END])
    return builder.compile()


class LangGraphScriptProvider:
    """Writer + critic agent pipeline. Requires ANTHROPIC_API_KEY."""

    name = "langgraph"

    def __init__(self) -> None:
        settings = get_settings()
        self.writer_model = settings.agent_writer_model
        self.critic_model = settings.agent_critic_model
        self.model = f"{self.writer_model}+critic:{self.critic_model}"
        self._graph = build_script_graph(self.writer_model, self.critic_model)

    def generate_script(self, brief: Brief, concept: Concept) -> dict[str, Any]:
        brief_summary = (
            f"Purpose: {brief.purpose}\n"
            f"Audience: {brief.audience}\n"
            f"Offer: {brief.offer}\n"
            f"Tone: {brief.tone}\n"
            f"Platforms: {', '.join(brief.platforms)}"
        )
        result = self._graph.invoke(
            {
                "brief_summary": brief_summary,
                "concept_body": concept.body,
                "draft": None,
                "issues": [],
                "revisions": 0,
            }
        )
        draft = result["draft"]
        scenes = [
            {
                "sequence": index + 1,
                "beat": scene["beat"],
                "caption": scene["caption"],
                "voiceover": scene["voiceover"],
                "visual_direction": scene["visual_direction"],
                "duration_seconds": scene["duration_seconds"],
            }
            for index, scene in enumerate(draft["scenes"])
        ]

        return {
            "version": 1,
            "concept_title": concept.title,
            "hook": draft["hook"],
            "cta": draft["cta"],
            "tone": brief.tone,
            "platform_targets": list(brief.platforms),
            "scenes": scenes,
            "captions": [scene["caption"] for scene in scenes],
            "agent_trace": {
                "revisions": result["revisions"],
                "unresolved_issues": result["issues"],
            },
        }
