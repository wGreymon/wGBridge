"""Runnable JSON adapter example; replace the three actions with an agent SDK."""
import json
import sys
import uuid

req = json.load(sys.stdin)
assert req["version"] == 1
if req["action"] == "plan":
    text = json.dumps([{"worker": req["workers"][0], "task": req["goal"]}], ensure_ascii=False)
elif req["action"] == "work":
    text = "示例收到任务 " + req["task"]
elif req["action"] == "ask":
    text = "示例收到提问 " + req["message"]
else:
    text = "\n".join(f'#{t["id"]} {t["state"]} {t["result"]}' for t in req["tasks"]) or "暂无任务"

print(json.dumps({"session": req["session"] or str(uuid.uuid4()), "text": text}, ensure_ascii=False))
