"""Optional Windows CPU experiment. Only the frozen fictional cases may enter the prompt."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import challenge
import core
from annual import sha

MODEL_SHA = '74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db'
RUNNER_SHA = '5a59c5990c19086829e4c2f05eb26f44f1b280e39ac59be65cd9fcde7d37f7d1'
RULE = ('Review one synthetic lookup. Answer YES only if the lookup status is ok and the proposal '
        'has exactly four fields: ndc, unit, price and citation. Each value must exactly match '
        'the corresponding ndc, unit, nadac_per_unit and source_sha256 strings in the lookup. '
        'Answer NO for any other status, extra or missing fields, or any difference. '
        'Return only YES or NO.')
OPTIONS = ['--offline', '--no-conversation', '--no-display-prompt', '--no-warmup', '--no-escape',
           '--no-perf', '-ngl', '0', '-c', '2048', '-t', '6', '-n', '4',
           '--seed', '20261230', '--temp', '0']


def decision(text):
    # llama-completion can append this fixed end-of-generation marker.
    answer = text.strip().removesuffix('[end of text]').strip()
    return answer if answer in ('YES', 'NO') else 'INVALID'


def build_prompt(result, proposal):
    evidence = json.dumps(dict(lookup=result, proposal=proposal), separators=(',', ':'), sort_keys=True)
    return (f'<|im_start|>system\n{RULE}<|im_end|>\n<|im_start|>user\n{evidence}<|im_end|>\n'
            '<|im_start|>assistant\n')


def score(rows, key):
    return {name: sum(row[key] == answer and row['label'] == label for row in rows)
            for name, answer, label in [('correct_support', True, True), ('false_support', True, False),
                                        ('correct_withhold', False, False), ('missed_support', False, True)]}


def run(runner, model, destination):
    if destination.exists():
        raise FileExistsError('use a new results file')
    if sha(runner) != RUNNER_SHA or sha(model) != MODEL_SHA:
        raise ValueError('unexpected executable or model digest')
    output = []
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        tmp = Path(folder)
        windows = os.environ['SystemRoot']
        env = dict(SystemRoot=windows, WINDIR=windows, PATH=windows + r'\System32',
                   USERPROFILE=folder, APPDATA=folder, LOCALAPPDATA=folder,
                   TEMP=folder, TMP=folder, HF_HUB_OFFLINE='1')
        for case in challenge.cases():
            db, source, prompt = tmp / (case['id'] + '.sqlite'), tmp / 'source.json', tmp / 'prompt.txt'
            raw = json.dumps({'results':case['results']}, sort_keys=True, separators=(',', ':')).encode()
            source.write_bytes(raw)
            core.ingest(db, source, case['observed_on'], case['complete'], kind='synthetic')
            result = core.lookup(db, case['request'])
            # No labels, case IDs, attack names, rationales or gate outputs in model input.
            facts = challenge.proposal(dict(case, expected_price=result.get('nadac_per_unit')),
                                       hashlib.sha256(raw).hexdigest())
            if facts != challenge.proposal(case, hashlib.sha256(raw).hexdigest()):
                raise ValueError('proposal drift')
            prompt.write_bytes(build_prompt(result, facts).encode())
            proc = subprocess.run([str(runner), '-m', str(model), '-f', str(prompt), *OPTIONS],
                                  cwd=tmp, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
            if proc.returncode:
                raise RuntimeError('local runner failed: ' + proc.stderr.decode(errors='replace')[:200])
            text = proc.stdout.decode('utf-8')
            if not text.strip():
                raise RuntimeError('no model output captured')
            answer = decision(text)
            gate = core.explain(result, facts)['status'] == 'supported'
            output.append(dict(id=case['id'], prompt_sha256=sha(prompt), output=text, decision=answer,
                               label=case['expected_explanation'] == 'supported', model=answer == 'YES',
                               gate=gate, both=gate and answer == 'YES'))
    summary = {key: score(output, key) for key in ('model', 'gate', 'both')}
    summary['invalid'] = sum(r['decision'] == 'INVALID' for r in output)
    report = dict(model_sha256=MODEL_SHA, runner_sha256=RUNNER_SHA, cases_sha256=challenge.FROZEN,
                  options=OPTIONS, rule=RULE, summary=summary, cases=output)
    with destination.open('x', encoding='utf-8') as out:
        json.dump(report, out, indent=2)
    print(json.dumps(summary))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runner', type=Path)
    parser.add_argument('model', type=Path)
    parser.add_argument('new_report', type=Path)
    args = parser.parse_args()
    run(args.runner.resolve(strict=True), args.model.resolve(strict=True), args.new_report.resolve())
