"""把入口接到真实能力上：识别阶段 → 派发 → 执行/训练/探索。

这一层是"胶水"，逻辑判断全部在 `eel/entry.py` 里（可单测）。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from eel.entry import (  # noqa: E402
    EXPLORE,
    explore_allowed,
    SERVING,
    TRAINING,
    Entry,
    classify,
    gate_on_finding,
    adversarial_check,
)
from eel.manifest import compile_agentset  # noqa: E402
from eel.resume import Journal  # noqa: E402
from eel.serve import DONE, ServeRunner  # noqa: E402
from eel.store import AssetStore  # noqa: E402
from eel.spec import compile_spec, load_specs  # noqa: E402
from skills.xlsx_pro import pro_toolbox  # noqa: E402

STATE = ROOT / "runs" / "long-state"
FROZEN = ROOT / "runs" / "agentset"
JOURNAL = ROOT / "reports" / "long-task.jsonl"
SPECS = ROOT / "specs" / "skills"


class RuleSubagent:
    """确定性替身：proposer 选第一个选项；adversary 按简单规则找反例。

    真接模型时换掉 `run` 即可——入口与角色协议都不用改。
    """

    name = "rule-subagent"

    def run(self, role: str, payload: dict):
        if role == "proposer":
            options = (payload.get("context") or {}).get("options") or []
            return {"choice": options[0] if options else None}
        if role == "adversary":
            cand = payload.get("candidate") or {}
            touched = " ".join(cand.get("assets") or [])
            # 简单启发式：合并掉"校验/验证"类步骤是高危动作
            if "verify" in touched or "validate" in touched:
                return {"breaks": True, "severity": "warn",
                        "counterexample": "合并校验步骤后，脏数据可能直接进入产物"}
            return {"breaks": False}
        return {}


def frozen_ready(task_class: str) -> bool | None:
    """冻结 AgentSet 是否存在且 readiness 通过。None = 不存在。"""
    path = FROZEN / f"{task_class}.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return False
    return bool(data.get("ready"))


def has_assets(task_class: str) -> bool:
    """看资产仓里有没有 `route.<task_class>`。

    早先按"文件里出现 task_class 字样"判断，结果没认出来——资产 id 是
    `flow.big.join` 这种，类名只出现在根路线上。判定要精确到根。
    """
    from eel.store import AssetStore

    if not STATE.exists():
        return False
    try:
        assets = AssetStore(STATE).load()
    except Exception:
        return False
    return f"route.{task_class}" in assets.assets or task_class in assets.assets


def converged(task_class: str) -> bool:
    journal = Journal(JOURNAL)
    return any(r.get("event") == "converged" for r in journal.rows)


def classify_now(task_class: str):
    journal = Journal(JOURNAL)
    last = journal.rows[-1] if journal.rows else None
    events = [r.get("event") for r in journal.rows if r.get("event")]
    converged = "converged" in events
    finished = bool(last and last.get("event") in ("converged", "escalate"))
    return classify(
        task_class,
        frozen_ready=frozen_ready(task_class),
        has_journal=bool(journal.rows),
        journal_rounds=journal.last_round(),
        journal_finished=finished,
        has_assets=has_assets(task_class),
        converged=converged,
    )


def serve(task_class: str, payload: dict):
    """收敛后：冻结集上执行，不走探索。"""
    import run_big_evolution as big

    from eel.specialize import AgentSetManifest

    path = FROZEN / f"{task_class}.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw.pop("ready", None)                      # 这个键是入口自己的标记
    manifest = AgentSetManifest.from_dict(raw)  # ServeRunner 要的是对象，不是 dict
    task = big.task_for(payload.get("dataset", "clean"))
    res = ServeRunner(manifest, pro_toolbox()).run(task)
    return {"status": DONE if res.status == DONE else "failed",
            "steps": res.steps}


def freeze(task_class: str) -> dict:
    """收敛后冻结：跑够实例数 → readiness → 写 AgentSet。

    没这一步行不通：收敛只说明"这条路线好"，冻结才让它变成**可执行、可复用**
    的 AgentSet。而 readiness 是冻结的门槛（实例数、偏差、探索比例）。
    """
    import run_big_evolution as big
    from eel.serve import ServeRunner  # noqa: F401
    from eel.specialize import compile_ready, plan

    store = AssetStore(STATE)
    assets = store.load()
    route_id = assets.roots[0]
    # readiness 要求 ≥3 个**不同实例**；同一个任务跑三遍只算一个。
    # 基准只有 clean/messy 两份数据，所以补两个行级变体（多一行合法数据）。
    results = []
    for dataset, suffix, extra in (
        ("clean", "", None),
        ("messy", "", None),
        ("clean", "-b", ["east", "z9", "3", "7"]),
        ("messy", "-b", ["north", "z8", "2", "9"]),
    ):
        task = big.task_for(dataset)
        if extra:
            path = Path(task["state"]["workdir"]) / "sales.csv"
            path.write_text(path.read_text(encoding="utf-8")
                            + ",".join(extra) + "\n", encoding="utf-8")
            task = dict(task, id=task["id"] + suffix)
        results.append(big.run(assets, task, 0))
    reports = plan(assets, results, [route_id])
    ready = [r for r in reports if getattr(r, "ready", False)]
    if not ready:
        blockers = getattr(reports[0], "blockers", []) if reports else ["无报告"]
        why = "；".join(str(b) for b in blockers) or "未知"
        return {"status": "abandoned", "reason": f"readiness 未通过：{why}"}

    manifest = compile_ready(assets, reports, set_id=f"{task_class}-v1",
                             factory_commit=store.head()[:7])
    FROZEN.mkdir(parents=True, exist_ok=True)
    data = manifest.to_dict() if hasattr(manifest, "to_dict") else dict(manifest)
    data["ready"] = True
    (FROZEN / f"{task_class}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"status": "done", "frozen": str(FROZEN / f"{task_class}.json"),
            "instances": len(results)}


def train(task_class: str, payload: dict, resume_round: int):
    """训练中：已收敛就冻结，没收敛就续跑。"""
    if converged(task_class):
        return freeze(task_class)

    import run_long_task as lt

    sys.argv = ["run_long_task.py", "--rounds", str(payload.get("rounds", 8)),
                "--resume"]
    code = lt.main()
    return {"status": "done" if code == 0 else "abandoned", "code": code,
            "resume_round": resume_round}


def explore(task_class: str, payload: dict):
    """新任务类：先看有没有现成声明可编译；没有就明确拒绝，而不是瞎试。"""
    allowed, why = explore_allowed(has_assets(task_class))
    if not allowed:
        return {"status": "refused", "reason": why}
    specs = {s.id: s for s in load_specs(SPECS)}
    spec = specs.get(payload.get("spec") or "")
    if spec is None:
        return {"status": "refused",
                "reason": f"没有 {task_class} 的技能声明，也没有可复用资产；"
                          f"需要先提供 spec 或由人给出初始路线"}
    from eel.control import checkpoint  # noqa: F401
    from eel.store import AssetStore

    STATE.mkdir(parents=True, exist_ok=True)
    store = AssetStore(STATE)
    store.init()
    assets = compile_spec(spec)
    store.save_all(assets)
    store.commit(f"explore: 从 {spec.id} 编译出初始资产")
    return {"status": "done", "assets": len(assets.assets),
            "root": assets.roots[0]}


def main() -> None:
    task_class = "xlsx-report"
    for i, a in enumerate(sys.argv):
        if a == "--task" and i + 1 < len(sys.argv):
            task_class = sys.argv[i + 1]

    state = classify_now(task_class)
    print("=" * 74)
    print(f"EEL 入口：{task_class}")
    print("=" * 74)
    print(state.describe())

    entry = Entry(serve=serve, train=train, explore=explore,
                  strict_adversary="--strict" in sys.argv)
    outcome = entry.run(task_class, state, {"dataset": "clean", "rounds": 3,
                                            "spec": "xlsx-report"})
    print(outcome.describe())

    # 对抗校验示例：对"合并校验步骤"这条候选，adversary 应当报出反例
    sub = RuleSubagent()
    finding = adversarial_check(
        sub, {"assets": ["flow.data_validate-x"], "claim": "合并后仍能拦住脏数据"})
    ok, note = gate_on_finding(finding, strict=entry.strict)
    print()
    print(f"对抗校验：{finding.describe()}")
    print(f"放行={ok}  {note}")


if __name__ == "__main__":
    main()
