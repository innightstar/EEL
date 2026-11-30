"""闭环控制器：学习率 + 死区 + 死区积分触发人工审核。

设计来自实践：训练期要快，但快会震荡；震荡靠死区压住；死区里待久了说明
"已经到极限、再试也没用"，这时该请人，而不是继续自动试。

三个部件的分工（这是第一版写错的地方，记下来）：

| 部件 | 作用 | 怎么算 |
|---|---|---|
| **P（比例）** | 快 | 本轮面积改善 / 目标改善。改善达标 → 满速；改善趋零 → 减速 |
| **D（微分）** | 稳 | 改善的**趋势**。改善在收窄就再压一点，防止冲过头 |
| **I（积分）** | 该请人了 | 只在**死区里**累积"改善缺口"，攒够阈值 → 人工审核 |

第一版把误差定义成 `目标改善 − 实际改善`，于是"改善很大"被算成负误差、
输出 0，直接停手——符号反了。改善大是**继续**的理由，不是停手的理由。

质量还没达标时不做调节：那不是"收敛问题"，是"能力缺失"，学习率直接满值，
先补上去再谈优化。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ControlConfig:
    setpoint_quality: float = 1.0
    setpoint_gain: float = 0.05      # 质量达标后，每轮期望的面积改善比例
    kp: float = 1.0
    kd: float = 0.35
    deadband_lr: float = 0.15        # 学习率低于它 → 进死区（停手）
    # 死区积分按「每轮缺口」累加，单轮最多 +1.0；阈值 2.0 ≈ 停在死区 2–3 轮
    review_threshold: float = 2.0    # 死区积分达到它 → 请人
    integral_limit: float = 4.0      # 抗积分饱和
    boost_rounds: int = 3            # 前几轮加速
    boost: float = 1.6
    max_lr: float = 1.0


@dataclass
class Control:
    lr: float
    deadband_area: float
    max_options: int
    escalate: bool = False
    reason: str = ""
    integral: float = 0.0
    gain: float = 0.0              # 本轮实际改善比例
    stopped_rounds: int = 0        # 已连续停手几轮

    def describe(self) -> str:
        state = "请人" if self.escalate else ("动" if self.lr > 0 else "停手")
        return (f"lr={self.lr:.2f} 改善={self.gain:+.1%} 积分={self.integral:+.3f} "
                f"死区±{self.deadband_area:.0f} → {state}"
                + (f"（{self.reason}）" if self.reason else ""))


@dataclass
class LoopController:
    cfg: ControlConfig = field(default_factory=ControlConfig)
    integral: float = 0.0
    prev_area: float | None = None
    prev_ratio: float | None = None
    stopped_rounds: int = 0
    history: list[Control] = field(default_factory=list)

    def observe(self, quality: float, area: float, round_index: int = 0) -> Control:
        cfg = self.cfg
        at_target = quality >= cfg.setpoint_quality - 1e-9

        if not at_target:
            # 能力缺失：不谈收敛，直接满速
            self.prev_area = None           # 上一段（失败态）的面积不可比
            self.prev_ratio = None
            self.integral = 0.0
            self.stopped_rounds = 0
            control = Control(lr=cfg.max_lr,
                              deadband_area=cfg.deadband_lr * max(area, 1.0),
                              max_options=3, gain=0.0,
                              reason="质量未达标，先补能力")
            self.history.append(control)
            return control

        if self.prev_area is None:
            # 刚刚达标：这条面积是压缩的**起点**，不是改善
            self.prev_area = area
            control = Control(lr=cfg.max_lr,
                              deadband_area=cfg.deadband_lr * area,
                              max_options=3,
                              reason="刚达标，开始压缩")
            self.history.append(control)
            return control

        gain = (self.prev_area - area) / self.prev_area if self.prev_area > 0 else 0.0
        ratio = gain / cfg.setpoint_gain
        d_ratio = 0.0 if self.prev_ratio is None else ratio - self.prev_ratio
        raw = cfg.kp * ratio + cfg.kd * d_ratio
        if round_index < cfg.boost_rounds:
            raw *= cfg.boost
        raw = max(0.0, min(cfg.max_lr, raw))

        in_deadband = raw < cfg.deadband_lr
        if in_deadband:
            raw = 0.0
            # 死区里累积「改善缺口」：这条路走不动了多久
            deficit = max(0.0, 1.0 - ratio)
            self.integral = min(cfg.integral_limit, self.integral + deficit)
            self.stopped_rounds += 1
        else:
            self.integral = 0.0
            self.stopped_rounds = 0

        escalate = self.integral >= cfg.review_threshold
        reason = ""
        if escalate:
            reason = (f"连续 {self.stopped_rounds} 轮改善低于死区，"
                      f"积分 {self.integral:.2f} ≥ {cfg.review_threshold:.1f}")

        control = Control(
            lr=raw,
            deadband_area=cfg.deadband_lr * area,
            max_options=max(1, min(3, int(round(max(raw, 0.3) * 3)))),
            escalate=escalate,
            reason=reason,
            integral=self.integral,
            gain=gain,
            stopped_rounds=self.stopped_rounds,
        )
        self.prev_area = area
        self.prev_ratio = ratio
        self.history.append(control)
        return control


# ---------------------------------------------------------------------------
# git 保底回滚：每个被接受的改动都留一次提交
# ---------------------------------------------------------------------------


def checkpoint(store, assets, message: str) -> str:
    """落盘并提交，返回 commit sha。

    这是"学习率敢放大"的前提：任何一步都能回退，才敢激进。
    """
    store.save_all(assets)
    return store.commit(message)


def rollback(store, sha: str):
    return store.load_at(sha)
