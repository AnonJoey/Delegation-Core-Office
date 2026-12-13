#!/bin/bash
# Ramo de medicao: N processos de pytest ao mesmo tempo, cada um com R rodadas do teste dos 24 clientes.
set -u
mkdir -p medir/saida
for w in $(seq 1 "$N"); do
  PYTEST_XDIST_WORKER=p$w MEDIR_RODADAS=$R MEDIR_CLIENTE=1 MEDIR_SAIDA=medir/saida/r.jsonl \
    python -m pytest -q -p no:cacheprovider tests/test_cliente_fino.py -k muitos > medir/saida/p$w.out 2>&1 &
done
wait
tail -qn1 medir/saida/p*.out
cat medir/saida/r.jsonl.* | python -c "
import json,sys,collections
L=[json.loads(l) for l in sys.stdin]
c=collections.Counter(' '.join(m.split()[1:5]) for l in L for m in l['medir'])
print('RESUMO', json.dumps({'fila': L[0]['fila'] if L else None, 'processos': $N, 'rodadas': len(L),
  'rodadas_com_perda': sum(1 for l in L if l['daemon'] != 24),
  'saidas_no_home_do_cliente': sum(l['home'] for l in L),
  'falhas_por_chamada': c}, sort_keys=True))
for l in L:
    if l['daemon'] != 24 or l['medir']:
        print('RODADA', json.dumps(l, sort_keys=True))
"
