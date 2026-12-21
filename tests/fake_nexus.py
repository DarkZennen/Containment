"""A stand-in for Nexus Mods that runs GraphQL against their published schema.

Schema: src/NexusMods.Networking.NexusWebApi/GraphQL/schema.graphql in
https://github.com/Nexus-Mods/NexusMods.App. Point NEXUS_SCHEMA at a copy."""
import io, json, os, sys, threading, urllib.parse, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from graphql import build_schema, graphql_sync

def mkzip(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for k, v in files.items(): z.writestr(k, v)
    return b.getvalue()

def mod(i, name, summary, end, files, reqs=(), adult=False, up="2026-11-20T10:00:00Z"):
    return dict(modId=i, name=name, summary=summary, version=files[0]["version"] if files else "", author="fixture author",
                uploader={"name": "fixture"}, endorsements=end, downloads=end * 31, updatedAt=up, createdAt=up, adultContent=adult,
                thumbnailUrl="{base}/thumb/%d.png" % i, modCategory={"name": "Gameplay"},
                description=f"[b]About[/b]<br />{summary}\n[list][*]One[*]Two[/list][url=x]link[/url]",
                modRequirements={"nexusRequirements": lambda info, **k: {"nodes": [dict(r) for r in reqs]}}, _files=files)

def file(i, name, ver, date, blob, cat="MAIN"):
    return dict(fileId=i, name=name, version=ver, category=cat, date=date, sizeInBytes=str(len(blob)), size=len(blob) // 1024,
                description="", primary=1, uri=f"{name}.zip", _blob=blob)

UE = {"modId": "35", "modName": "UE4SS", "externalRequirement": False, "url": "", "notes": ""}
LUA1, LUA2 = mkzip({"Bench/Scripts/main.lua": "v1", "Bench/cfg.json": "d"}), mkzip({"Bench/Scripts/main.lua": "v2", "Bench/cfg.json": "d"})
PAK = mkzip({"Sound_P.pak": "x" * 5000, "Sound_P.ucas": "y", "Sound_P.utoc": "z"})

def world():
    ms = [mod(112, "Better Workbench", "Adds crafting queues to the workbench.", 900,
              [file(502, "Bench Final", "1.5", 1763000500, LUA2), file(501, "Better Workbench", "1.4", 1761000000, LUA1, "OLD_VERSION")], [UE]),
          mod(58, "Retro Audio Pack", "Replaces weapon &amp; alarm sounds.", 450, [file(601, "Retro Audio", "2.1", 1760000000, PAK),
              file(602, "No alarms", "2.1", 1760000100, PAK + b"", "OPTIONAL")]),
          mod(77, "Hidden thing", "Adult flagged.", 5, [file(701, "x", "1", 1750000000, PAK)], adult=True)]
    return ms + [mod(1000 + i, f"Filler mod {i:02}", "Placeholder entry used to test paging.", 60 - i, []) for i in range(43)]

class Fake:
    KEY = "good-key"
    def __init__(self, premium=True):
        self.schema = build_schema(open(os.environ["NEXUS_SCHEMA"]).read(), assume_valid=True)
        self.mods, self.premium, self.calls, self.nxm, self.cdn = world(), premium, [], "nxmkey", "plain"
        outer = self
        class H(BaseHTTPRequestHandler):
            def log_message(s, *a): pass
            def out(s, code, body, ct="application/json"):
                if not isinstance(body, bytes): body = json.dumps(body).encode()
                s.send_response(code); s.send_header("Content-Type", ct); s.send_header("Content-Length", str(len(body))); s.end_headers()
                s.wfile.write(body)
            def do_POST(s):
                q = json.loads(s.rfile.read(int(s.headers["Content-Length"]))); outer.calls.append(("gql", dict(s.headers), q))
                r = graphql_sync(outer.schema, q["query"], outer.root(), variable_values=q.get("variables"))
                s.out(200, r.formatted)
            def do_GET(s):
                u = urllib.parse.urlsplit(s.path); q = dict(urllib.parse.parse_qsl(u.query)); outer.calls.append((u.path, dict(s.headers), q))
                if u.path.startswith("/thumb/"): return s.out(200, outer.thumb(int(u.path[7:-4])), "image/png")
                if u.path.startswith("/cdn/"):
                    b = outer.f(int(u.path.split("/")[2]))["_blob"]
                    s.send_response(200); s.send_header("Content-Length", str(len(b)))
                    if u.path.endswith("/get"): s.send_header("Content-Disposition", "attachment; filename*=UTF-8''Better%20Bench-112-1-5.zip")
                    s.end_headers(); return s.wfile.write(b)
                if s.headers.get("apikey") != outer.KEY: return s.out(401, {"message": "bad"})
                if u.path.endswith("validate.json"): return s.out(200, {"name": "Tester", "user_id": 7, "is_premium": outer.premium})
                if u.path.endswith("download_link.json"):
                    if not outer.premium and q.get("key") != outer.nxm: return s.out(403, {"message": "premium"})
                    i = int(u.path.split("/")[-2])
                    path = {"plain": f"/cdn/{i}/Some File ({i})-{i}.zip", "bare": f"/cdn/{i}/blob", "disp": f"/cdn/{i}/get"}[outer.cdn]
                    return s.out(200, [{"name": "CDN", "short_name": "c", "URI": f"{outer.base}{path}?md5=a+b/c==&expires=1"}])
                s.out(404, {})
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H); self.base = f"http://127.0.0.1:{self.srv.server_port}"
        for m in self.mods: m["thumbnailUrl"] = m["thumbnailUrl"].format(base=self.base)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
    def f(self, i): return next(f for m in self.mods for f in m["_files"] if f["fileId"] == i)
    def thumb(self, i):
        import struct, zlib
        w, h = 96, 54; c = bytes([(i * 53) % 130 + 40, (i * 97) % 120 + 50, (i * 31) % 110 + 60])
        raw = b"".join(b"\0" + bytes(min(255, v + y) for _ in range(w) for v in c) for y in range(h))
        ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
        return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")
    def root(self):
        def mods(info, filter=None, sort=None, count=20, offset=0, **k):
            assert filter["gameDomainName"][0]["value"] == "abioticfactor"
            want = (filter.get("name") or [{"value": ""}])[0]["value"].lower()
            r = [m for m in self.mods if want in m["name"].lower()]; key = next(iter(sort[0]))
            r.sort(key=lambda m: m[key], reverse=True)
            return {"totalCount": len(r), "nodes": r[offset:offset + count]}
        def files(info, gameId, modId):
            assert str(gameId) == "5853"; return next((m["_files"] for m in self.mods if str(m["modId"]) == str(modId)), [])
        def legacy(info, ids, **k):
            assert all(i["gameId"] == 5853 for i in ids); w = {i["modId"] for i in ids}
            return {"nodes": [m for m in self.mods if m["modId"] in w]}
        return {"mods": mods, "modFiles": files, "legacyMods": legacy, "game": lambda info, **k: {"id": 5853}}

if __name__ == "__main__":
    f = Fake(premium=sys.argv[1] == "premium"); print(f.base, flush=True); threading.Event().wait()
