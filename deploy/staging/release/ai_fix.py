import json, urllib.request
P = env["muk_ai.provider"].search([("name", "=", "google")], limit=1)
M = env["muk_ai.model"].with_context(active_test=False)
def model(name, modality):
    return M.search([("provider_id", "=", P.id), ("technical_name", "=", name), ("modality", "=", modality)], limit=1)
lite = model("gemini-3.5-flash-lite", "chat")
lite_dec = model("gemini-3.5-flash-lite", "decision")
print("AIFIX before", P.default_chat_model_id.technical_name, P.default_image_model_id.technical_name,
      getattr(P, "decision_parallel", None), P.rate_limit)
for a in env["muk_ai.agent"].with_context(active_test=False).search([]):
    print("AIFIX agent", a.id, a.name, a.model_id.technical_name, a.image_model_id.technical_name, a.web_search,
          a.enable_image_generation, a.enable_code_interpreter)
# Models the key can use (read-only listing)
try:
    req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
                                 headers={"x-goog-api-key": P.api_key})
    names = [m["name"].split("/")[-1] for m in json.load(urllib.request.urlopen(req, timeout=30)).get("models", [])]
    print("AIFIX listed", " ".join(n for n in names if "gemma" in n or "lite" in n or "hydrogen" in n))
except Exception as e:
    print("AIFIX list error", str(e)[:200])
vals = {"default_chat_model_id": lite.id, "default_image_model_id": False, "rate_limit": 15}
if "decision_parallel" in P._fields:
    vals["decision_parallel"] = 1
if "default_decision_model_id" in P._fields and lite_dec:
    vals["default_decision_model_id"] = lite_dec.id
P.write(vals)
for a in env["muk_ai.agent"].with_context(active_test=False).search([]):
    a.write({"model_id": lite.id if (a.model_id and a.model_id.provider_id == P) or not a.model_id else a.model_id.id,
             "image_model_id": False, "web_search": "off",
             "enable_image_generation": False, "enable_code_interpreter": False})
env.cr.commit()
# One direct test call on the chat model, to prove quota and key
try:
    body = json.dumps({"contents": [{"role": "user", "parts": [{"text": "Reply with the word OK."}]}]}).encode()
    req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{lite.technical_name}:generateContent",
                                 data=body, headers={"x-goog-api-key": P.api_key, "Content-Type": "application/json"})
    out = json.load(urllib.request.urlopen(req, timeout=60))
    print("AIFIX test", lite.technical_name, out["candidates"][0]["content"]["parts"][0]["text"][:40].strip())
except urllib.error.HTTPError as e:
    print("AIFIX test error", e.code, e.read()[:300])
print("AIFIX after", P.default_chat_model_id.technical_name, P.default_image_model_id.technical_name,
      getattr(P, "decision_parallel", None), P.rate_limit)
