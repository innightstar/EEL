from pathlib import Path

p = Path("eel/acpclient.py")
s = p.read_text(encoding="utf-8")

old = '''    def session_for(self, bucket: str) -> str:
        """已知且在进程内 → 复用；否则新建并记住。

        注意：ACP 的 session 活在**进程内**，进程重启后旧 id 不再可用，
        所以要能识别"进程重启"并重建。
        """
        session_id = self._map.get(bucket, "")
        if session_id:
            try:
                # 用一次 set_config_option 探活：会话不存在会报错
                self.server.call("session/set_config_option",
                                 {"sessionId": session_id, "configId": "model",
                                  "value": self._current_model(session_id)},
                                 timeout=30)
                return session_id
            except Exception:
                self._map.pop(bucket, None)
        session_id = self.server.new_session(self.workdir(bucket))
        self._map[bucket] = session_id
        self._save()
        return session_id

    def _current_model(self, session_id: str) -> str:
        return ""     # 空值 = 保持当前；探活只需要不出错
'''

new = '''    def session_for(self, bucket: str) -> str:
        """拿到这个 peer 的会话：先 resume，不行就新建。

        ACP 的 session 活在**进程内**，进程重启后旧 id 不再可用；但服务端
        带持久化，`session/resume` 可以把磁盘上的会话接回来。所以顺序是：
        resume（接回历史）→ new（重开）。**不猜、不静默丢历史。**
        """
        session_id = self._map.get(bucket, "")
        workdir = self.workdir(bucket)
        if session_id and self.server.resume(session_id, workdir):
            return session_id
        session_id = self.server.new_session(workdir)
        self._map[bucket] = session_id
        self._save()
        return session_id
'''
assert old in s, "anchor missing"
s = s.replace(old, new, 1)

# AcpServer 加 resume
anchor = '''    def prompt(self, session_id: str, text: str,'''
add = '''    def resume(self, session_id: str, cwd: str | Path) -> bool:
        """把磁盘上持久化的会话接回这个进程。失败返回 False，由调用方新建。"""
        try:
            self.call("session/resume",
                      {"sessionId": session_id, "cwd": str(cwd),
                       "mcpServers": []}, timeout=60)
            return True
        except Exception:
            return False

    def prompt(self, session_id: str, text: str,'''
assert anchor in s
s = s.replace(anchor, add, 1)
p.write_text(s, encoding="utf-8", newline="")
print("acpclient: resume 优先")
