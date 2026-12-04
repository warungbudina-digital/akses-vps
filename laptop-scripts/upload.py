import json, sys, urllib.request
from websocket import create_connection
sel = sys.argv[1]
path = sys.argv[2]  # path file lokal di laptop
ts = [t for t in json.load(urllib.request.urlopen("http://127.0.0.1:9222/json/list", timeout=5))
      if t.get("type") == "page" and t.get("id", "").startswith(sel)]
t = ts[0]
ws = create_connection(t["webSocketDebuggerUrl"], timeout=10); ws.settimeout(10)
mid = 0
def call(method, params=None):
    global mid; mid += 1
    ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
    while True:
        r = json.loads(ws.recv())
        if r.get("id") == mid: return r
call("DOM.enable")
call("Page.bringToFront")
doc = call("DOM.getDocument", {"depth": -1})
root = doc["result"]["root"]["nodeId"]
q = call("DOM.querySelector", {"nodeId": root, "selector": "input[type=file]"})
node = q.get("result", {}).get("nodeId", 0)
print("file input nodeId:", node)
if not node:
    print("NO_FILE_INPUT"); ws.close(); sys.exit(1)
r = call("DOM.setFileInputFiles", {"files": [path], "nodeId": node})
print("setFileInputFiles resp:", json.dumps(r).replace(path, "<path>")[:200])
ws.close()
