#!/usr/bin/env bash
# Cola única de OOF: una receta a la vez, alternando folds (salta las que ya existen).
# Antes de cada corrida espera a que la GPU baje de 75 °C si pasó de 83 °C.
# Uso: bash train/stacking/queue.sh "B A" receta1 receta2 ...   (desde la raíz del repo)
# PYTHON elige el intérprete (p. ej. PYTHON=.venv/Scripts/python en Windows con venv).
folds=$1; shift
mkdir -p logs
cool() {
  command -v nvidia-smi >/dev/null || return 0
  t=$(nvidia-smi --query-gpu=temperature.gpu --format=csv,noheader,nounits | head -1)
  if [ "${t:-0}" -ge 83 ]; then
    echo "GPU a ${t} °C: pausa de enfriamiento"
    while [ "$(nvidia-smi --query-gpu=temperature.gpu --format=csv,noheader,nounits | head -1)" -ge 75 ]; do sleep 15; done
  fi
}
for recipe in "$@"; do
  for fold in $folds; do
    [ -f oof/$fold/${recipe}_s0.npy ] && continue
    cool
    PYTHONIOENCODING=utf-8 "${PYTHON:-python}" -u train/stacking/oof_net.py \
      --component models/paso4_00utc/${recipe}_seed0.json --fold $fold --seed 0 \
      > logs/oof_${recipe}_${fold}.log 2>&1
    grep -E "^OOF|Traceback|Error" logs/oof_${recipe}_${fold}.log | tail -1
  done
done
echo "cola terminada"
