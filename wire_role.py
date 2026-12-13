from pathlib import Path

# 1) Bot: 门控上下文先记"谁说的"，并把参与角度传下去
p = Path("eel/onebot.py")
s = p.read_text(encoding="utf-8")
old = '''            self.gate.remember(f"{incoming.sender_name}：{incoming.text}")'''
new = '''            self.gate.remember(f"{incoming.sender_name}：{incoming.text}")
            decision = self.gate.decide(incoming)'''
if "decision = self.gate.decide(incoming)\n            print(" not in s:
    s = s.replace('''            decision = self.gate.decide(incoming)
            print(f"[门控] {'回' if decision.respond else '不回'}"
                  f" trigger={decision.trigger} {decision.reason}", flush=True)''',
                  '''            print(f"[门控] {'参与' if decision.respond else '旁观'}"
                  f" role={decision.role} angle={decision.angle!r}"
                  f" conf={decision.confidence:.2f} {decision.reason}",
                  flush=True)''')
p.write_text(s, encoding="utf-8", newline="")
print("onebot: 门控日志带角色/角度")

# 2) AcpBackedChat: 把 [参与] 说明注入 prompt
q = Path("eel/acpclient.py")
t = q.read_text(encoding="utf-8")
old2 = '''        if self.persona is not None:
            prompt = self.persona.prompt_block() + "\\n\\n" + prompt'''
new2 = '''        # 参与角度：告诉它"以什么身份介入"，而不是让它自己猜
        gate_info = getattr(text, "gate", {}) or {}
        if gate_info.get("respond"):
            try:
                from .gate import Decision

                angle = Decision(
                    respond=True, trigger=str(gate_info.get("trigger") or ""),
                    role=str(gate_info.get("role") or "observe"),
                    angle=str(gate_info.get("angle") or ""),
                    confidence=float(gate_info.get("confidence") or 0),
                    reason=str(gate_info.get("reason") or "")).render_angle()
            except Exception:
                angle = ""
            if angle:
                prompt = angle + "\\n\\n" + prompt

        if self.persona is not None:
            prompt = self.persona.prompt_block() + "\\n\\n" + prompt'''
assert old2 in t, "persona anchor"
t = t.replace(old2, new2, 1)
q.write_text(t, encoding="utf-8", newline="")
print("acpclient: 注入参与角度")
