# fake_gemini.py - stand-in for vertex ai (gemini) in the ci integration tests. runs as its own
# container (docker-compose.ci.yml); the api's google-genai client is pointed here w
# GOOGLE_VERTEX_BASE_URL, so the api code runs unchanged - no gemini cost, same answer every run.
# only python's standard library, so the container is just the plain python image.
#
# answers the 2 kinds of calls the api makes:
#   ...:embedContent    -> the same vector for every patient (seed.sql's embeddings point the same way)
#   ...:generateContent -> json shaped like the pydantic schema the api asked for (matching_api.py).
#                          which schema = which field name is in the request
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIMS = 768  # retrieval_api.EMBED_DIMENSIONS
VECTOR = [1.0] + [0.0] * (DIMS - 1)  # one-hot, same as seed.sql's '[1,0,0,...]'

CRITERION_ID = re.compile(r"\[(NCT\d{8}-[a-z]+-\d+)\]")  # "[NCT00000002-inclusion-0] text"
NCT_ID = re.compile(r'"nct_id": "(NCT\d{8})"')  # the trial lists are json in the prompt


def answer(body):
    # body = the request json as text. prompt = the text the api sent gemini
    prompt = json.loads(body)["contents"][0]["parts"][0]["text"]
    ids = CRITERION_ID.findall(prompt)
    trials = list(dict.fromkeys(NCT_ID.findall(prompt)))
    # check exclusion_verdicts before verdicts (one name contains the other)
    if "exclusion_verdicts" in body:  # step 5 confirm: no exclusion applies -> confirmed
        return {"exclusion_verdicts": [{"criterion_id": i, "verdict": "does_not_apply", "reason": "fake"}
                                       for i in ids],
                "decision": "confirmed", "clinical_reasoning": "fake reasoning",
                "patient_explanation": "fake explanation"}
    if "verdicts" in body:  # step 3 inclusion check: every criterion met
        return {"verdicts": [{"criterion_id": i, "verdict": "met", "reason": "fake"} for i in ids]}
    if "best_nct_id" in body:  # step 4 pick best: the first trial listed
        return {"best_nct_id": trials[0], "reasoning": "fake pick",
                "ranking": [{"nct_id": n, "summary": "fake"} for n in trials]}
    if "relevance" in body:  # step 2 rerank: keep the order
        return {"trials": [{"nct_id": n, "relevance": 5, "reason": "fake"} for n in trials]}
    raise ValueError("unknown schema")


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        if self.path.endswith(":embedContent"):
            reply = {"embedding": {"values": VECTOR}}
        elif self.path.endswith(":generateContent"):
            text = json.dumps(answer(body))
            reply = {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]},
                                     "finishReason": "STOP"}]}
        else:
            self.send_error(404, f"fake gemini doesn't know {self.path}")
            return
        data = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    print("fake gemini on :8080", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
