"""승인한 학습 데이터(data/sft/train.jsonl)로 A.X-4.0-Light에 QLoRA 어댑터를 학습한다.

2026-11-23 1차 시험에 쓴 스크립트 그대로다 (결과: data/sft/lora_try1/, 문서/보고서/개발문서/파인튜닝_과정_기록.md 4절).
- 답(assistant) 부분만 학습한다 (질문·근거 토큰은 정답에서 뺌, -100).
- 1536토큰이 넘는 예시는 뺀다 (8GB GPU 메모리 한계). 앞 16개(시드 0으로 섞은 뒤)는 학습에 안 넣고 검증 손실만 잰다.
- 서버를 끄고 실행한다 (GPU 8GB에서 최대 약 7.1GB 사용). peft가 필요하다: pip install peft==0.21.3

사용 (ask-campus 폴더에서):
  .venv/Scripts/python scripts/export_sft.py
  .venv/Scripts/python scripts/train_lora.py data/sft/train.jsonl data/sft/lora_try2
"""
import json
import random
import sys
import time

import torch
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

SRC, OUT = sys.argv[1], sys.argv[2]
MAXLEN, EPOCHS, LR, ACC, VAL = 1536, 3, 2e-4, 4, 16
NAME = "skt/A.X-4.0-Light"

tok = AutoTokenizer.from_pretrained(NAME)
data = []
for line in open(SRC, encoding="utf-8"):
    msgs = json.loads(line)["messages"]
    prompt = tok.apply_chat_template(msgs[:-1], tokenize=True, add_generation_prompt=True)
    full = tok.apply_chat_template(msgs, tokenize=True)
    if len(full) > MAXLEN or full[:len(prompt)] != prompt:
        continue
    data.append((full, len(prompt)))
random.seed(0)
random.shuffle(data)
val, train = data[:VAL], data[VAL:]
print(f"학습 {len(train)} / 검증 {len(val)}", flush=True)

q = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_use_double_quant=True)
m = AutoModelForCausalLM.from_pretrained(NAME, quantization_config=q, device_map={"": 0}, dtype=torch.bfloat16)
for p in m.parameters():
    p.requires_grad = False
m.config.use_cache = False
m.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
m.enable_input_require_grads()
m = get_peft_model(m, LoraConfig(r=8, lora_alpha=16, lora_dropout=0.05, target_modules=["q_proj", "v_proj"], task_type="CAUSAL_LM"))
params = [p for p in m.parameters() if p.requires_grad]
opt = torch.optim.AdamW(params, lr=LR)
total = EPOCHS * len(train) // ACC
sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / 5) * max(0.0, 1 - s / total))


def loss_of(ids, plen):
    x = torch.tensor([ids], device="cuda")
    y = x.clone()
    y[:, :plen] = -100
    return m(input_ids=x, labels=y).loss


def val_loss():
    m.eval()
    with torch.no_grad():
        r = sum(loss_of(i, p).item() for i, p in val) / len(val)
    m.train()
    return r


print(f"학습 전 검증 손실 {val_loss():.4f}", flush=True)
m.train()
step, t0 = 0, time.time()
for ep in range(EPOCHS):
    random.shuffle(train)
    run = 0.0
    for k, (ids, plen) in enumerate(train, 1):
        loss = loss_of(ids, plen) / ACC
        loss.backward()
        run += loss.item()
        if k % ACC == 0:
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            opt.step()
            sched.step()
            opt.zero_grad()
            step += 1
            if step % 5 == 0:
                print(f"  걸음 {step}/{total} 손실 {run / 5:.4f} ({time.time() - t0:.0f}초)", flush=True)
                run = 0.0
    print(f"{ep + 1}회차 끝: 검증 손실 {val_loss():.4f}, 최대 {torch.cuda.max_memory_allocated() / 1e9:.2f}GB", flush=True)
m.save_pretrained(OUT)
json.dump([tok.decode(i[p:]) for i, p in val], open(f"{OUT}/val_answers.json", "w", encoding="utf-8"), ensure_ascii=False)
print("저장", OUT)
