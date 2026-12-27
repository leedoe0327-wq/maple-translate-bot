#!/usr/bin/env bash
# 오픈소스 번역 모델 준비: 설치 → 서버 켜기 → 모델 내려받기
MODEL="${LLM_MODEL:-translategemma:12b}"
up() { curl -sf -m 3 http://127.0.0.1:11434/api/version >/dev/null; }
command -v ollama >/dev/null || curl -fsSL https://ollama.com/install.sh | sh
sleep 3
up || nohup ollama serve >/tmp/ollama_serve.log 2>&1 &
for i in $(seq 60); do up && break; sleep 1; done
up && echo "서버 켜짐" || echo "서버 안 켜짐"
for i in 1 2 3 4 5; do
  ollama pull "$MODEL" >/tmp/ollama_pull.log 2>&1 && echo "모델 준비 완료" && break
  echo "내려받기 실패 $i: $(tail -c 200 /tmp/ollama_pull.log)"; sleep 10
done
