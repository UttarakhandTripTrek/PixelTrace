from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import StateSnapshot
from langsmith import tracing_context


STAGES = ("scan", "group", "evidence", "label")
CONTENT_STAGES = ("describe", "seo")
DEPENDENCIES = {
    "scan": (), "group": ("scan",), "evidence": ("group",), "label": ("evidence",),
    "describe": ("group",), "seo": ("describe", "label"), "review": ("label",),
}


def merge_reports(existing, update):
    return {} if update is None else existing | update


class ArchiveRun(TypedDict):
    revision: str
    reports: Annotated[dict[str, Any], merge_reports]


class GraphRunner:
    def __init__(self, checkpoint, execute, thread_id="archive", stages=STAGES):
        self.checkpoint = checkpoint
        self.execute = execute
        self.thread_id = thread_id
        self.stages = stages

    def workflow(self, saver, observe):
        def processing(stage, kind, **details):
            if kind == "processing":
                observe(stage, kind, **details)

        def node(stage):
            def run(state):
                observe(stage, "started")
                try:
                    report = self.execute(stage, processing)
                except Exception as exc:
                    observe(stage, "failed", error=str(exc))
                    raise
                observe(stage, "completed", report=report)
                return {"reports": {stage: report}}

            return run

        def chain(workflow, stages):
            for stage in stages:
                workflow.add_node(stage, node(stage))
            for previous, following in zip((START, *stages), (*stages, END)):
                workflow.add_edge(previous, following)

        workflow = StateGraph(ArchiveRun)
        if "describe" not in self.stages:
            chain(workflow, self.stages)
        else:
            archive = StateGraph(ArchiveRun)
            chain(archive, ("evidence", "label", "seo"))
            workflow.add_node("archive", archive.compile())
            for stage in ("scan", "group", "describe"):
                workflow.add_node(stage, node(stage))
            workflow.add_edge(START, "scan")
            workflow.add_edge("scan", "group")
            workflow.add_edge("group", "archive")
            workflow.add_edge("group", "describe")
            workflow.add_edge(["archive", "describe"], END)
        return workflow.compile(checkpointer=saver)

    def run(self, revision, observe, force=False):
        config = {"configurable": {"thread_id": self.thread_id}}
        with tracing_context(enabled=False), SqliteSaver.from_conn_string(str(self.checkpoint)) as saver:
            graph = self.workflow(saver, observe)
            checkpoint = graph.get_state(config, subgraphs=True)
            # The reducer merges concurrent results. A fresh invocation clears old reports first.
            if not force and checkpoint.values.get("revision") == revision:
                reports = dict(checkpoint.values["reports"])
                for task in checkpoint.tasks:
                    if isinstance(task.state, StateSnapshot):
                        reports.update(task.state.values.get("reports", {}))
                for stage, result in reports.items():
                    observe(stage, "restored", report=result)
                if not checkpoint.next:
                    return checkpoint.values["reports"]
                return graph.invoke(None, config, durability="sync")["reports"]
            return graph.invoke({"revision": revision, "reports": None}, config, durability="sync")["reports"]
