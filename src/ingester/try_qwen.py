# try_qwen.py - scratch script: load qwen locally and ask it about one criterion
# pick_device + model loading borrowed from quiz-3 babykev (src/babykev/model.py)
# run: uv run --group llm python try_qwen.py "some criterion text"
import sys

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

# instruct version = trained to follow instructions (babykev uses base qwen,
# but for prompting w/o fine-tuning we want instruct)
MODEL_NAME = "Qwen/Qwen2.5-1.5B-Instruct"


def pick_device():
    # from babykev: nvidia gpu if there is one (e.g. gcp vm), then apple gpu (mps), then cpu
    if torch.cuda.is_available():
        return "cuda"
    return "mps" if torch.backends.mps.is_available() else "cpu"


def load_model(name=MODEL_NAME):
    # first run downloads the model (~3gb) to ~/.cache/huggingface, after that it loads from disk
    device = pick_device()
    tok = AutoTokenizer.from_pretrained(name)
    # float16 = half precision, halves memory on gpu; cpu needs float32
    dtype = torch.float16 if device != "cpu" else torch.float32
    model = AutoModelForCausalLM.from_pretrained(name, dtype=dtype)
    model.to(device)
    return tok, model, device


def ask(tok, model, device, prompt, system=None, max_new_tokens=200):
    # instruct models expect chat format - apply_chat_template wraps our text in
    # qwen's special tokens marking the user turn + where the assistant reply starts
    messages = []
    if system:
        # system message = standing instructions the model follows for every request
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    text = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    inputs = tok(text, return_tensors="pt").to(device)

    # do_sample=False -> always pick most likely next token (= temperature 0),
    # so same input gives same output every run
    out = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)

    # output includes our prompt tokens too - slice those off, keep only the reply
    new_tokens = out[0][inputs["input_ids"].shape[1]:]
    return tok.decode(new_tokens, skip_special_tokens=True)


def ask_batch(tok, model, device, prompts, system=None, max_new_tokens=200):
    # same as ask(), but many prompts in 1 generate call -> the gpu works on all of them at
    # once instead of 1 at a time (much faster on a gpu, ~same on cpu)
    texts = []
    for prompt in prompts:
        messages = [{"role": "system", "content": system}] if system else []
        messages.append({"role": "user", "content": prompt})
        texts.append(tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True))

    # prompts have different lengths -> pad the short ones so they stack into 1 tensor.
    # pad on the LEFT: the model writes its reply after the last token, so every prompt
    # has to end at the same spot (right padding would put pad tokens between prompt + reply)
    tok.padding_side = "left"
    inputs = tok(texts, return_tensors="pt", padding=True).to(device)
    out = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False,
                         pad_token_id=tok.pad_token_id)

    # all prompts end at the same position (left padding) -> slice the same spot for each
    new_tokens = out[:, inputs["input_ids"].shape[1]:]
    return tok.batch_decode(new_tokens, skip_special_tokens=True)


if __name__ == "__main__":
    # python try_qwen.py "some criterion text" -> ask about that criterion
    criterion = sys.argv[1] if len(sys.argv) > 1 else (
        "No prior treatment with CDK4/6 inhibitors within the last 12 months"
    )
    tok, model, device = load_model()
    print(f"running {MODEL_NAME} on {device}")

    prompt = (
        "here is one eligibility criterion from a breast cancer clinical trial:\n\n"
        f"{criterion}\n\n"
        "in one or two sentences, explain what a patient must or must not have to meet it."
    )
    print(ask(tok, model, device, prompt))
