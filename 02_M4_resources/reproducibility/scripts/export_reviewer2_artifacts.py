"""Export IEEE-ready figures and tables from the Reviewer 2 result CSVs."""

import argparse
import csv
import json
from pathlib import Path
import shutil
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / 'results/reviewer2_comparisons'
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--manuscript-dir', type=Path, default=RESULTS / 'artifacts')
DEST = parser.parse_args().manuscript_dir
DEST.mkdir(parents=True, exist_ok=True)
with (RESULTS / 'summary.csv').open() as stream:
    ROWS = list(csv.DictReader(stream))


def row(scene, strategy):
    return next(r for r in ROWS if r['scenario'] == scene and r['strategy'] == strategy)


def value(scene, strategy, name):
    return float(row(scene, strategy)[name])


def hl(text):
    return '\\hl{' + text + '}'


plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 8,
                     'axes.titlesize': 9, 'axes.labelsize': 8,
                     'legend.fontsize': 8, 'xtick.labelsize': 8, 'ytick.labelsize': 8,
                     'pdf.fonttype': 42, 'ps.fonttype': 42})
COLORS = {'static': '#176195', 'dynamic': '#b84a35'}
LABELS = {'static': 'Static (60 s)', 'dynamic': 'Dynamic (180 s)'}
fig, axes = plt.subplots(2, 2, figsize=(7.3, 5.8))
fig.subplots_adjust(left=0.105, right=0.98, bottom=0.14, top=0.90, hspace=0.43, wspace=0.35)
x = np.arange(3)
for ax, (metric, ylabel, title) in zip(axes.flat[:3], (
        ('decoded_fps', 'Change in decoded rate (images/s)', '(a) Decoded-rate change from H = 1'),
        ('latency_ms', 'Change in mean latency (ms)', '(b) Latency change from H = 1'),
        ('psnr_y_db', 'Change in quality proxy (dB)', '(c) Quality change from H = 1'))):
    for index, scene in enumerate(('static', 'dynamic')):
        base = value(scene, 'H1', metric)
        y = [value(scene, f'H{h}', metric) - base for h in (1, 2, 3)]
        ax.bar(x + (index - 0.5) * 0.34, y, width=0.31, color=COLORS[scene], label=LABELS[scene])
    ax.axhline(0, color='0.25', linewidth=0.7)
    ax.set(xticks=x, xticklabels=['1', '2', '3'], xlabel='Planning horizon H', ylabel=ylabel, title=title)
    ax.grid(axis='y', alpha=0.18)
ax = axes[1, 1]
for scene, marker in (('static', 'o'), ('dynamic', 's')):
    y = [value(scene, f'H{h}', 'local_median_decision_ms') for h in (1, 2, 3)]
    ax.plot(x, y, marker=marker, color=COLORS[scene], linewidth=1.6, label=LABELS[scene])
ax.set(xticks=x, xticklabels=['1\n5,184', '2\n43,200', '3\n77,760'],
       xlabel='H / total candidate evaluations\nper scenario',
       ylabel='Median local decision time (ms)', yscale='log',
       title='(d) Local Apple M4 decision time')
ax.grid(axis='y', which='both', alpha=0.18)
fig.legend([Patch(color=COLORS[s]) for s in ('static', 'dynamic')],
           [LABELS[s] for s in ('static', 'dynamic')],
           loc='upper center', bbox_to_anchor=(0.5, 0.995), ncol=2, frameon=False)
fig.savefig(RESULTS / 'reviewer2_horizon_results.pdf')
fig.savefig(RESULTS / 'reviewer2_horizon_results.png', dpi=200)
plt.close(fig)

strategies = ['a0', 'R150', 'R250', 'F8', 'G6', 'A6', 'drop_old', 'H1']
labels = [r'$a_0$', 'R150', 'R250', 'F8', 'G6', 'A6', 'Dold', 'H1']
barcolors = ['#176195'] + ['#ca8745'] * 6 + ['#2b7c5a']
fig, axes = plt.subplots(2, 3, figsize=(7.3, 5.8))
fig.subplots_adjust(left=0.09, right=0.985, bottom=0.17, top=0.92, hspace=0.55, wspace=0.38)
for si, scene in enumerate(('static', 'dynamic')):
    for mi, (metric, ylabel) in enumerate((('decoded_fps', 'Decoded rate (images/s)'),
                                         ('latency_ms', 'Mean latency (ms)'),
                                         ('psnr_y_db', 'Quality proxy (dB)'))):
        ax = axes[si, mi]
        ax.bar(np.arange(8), [value(scene, name, metric) for name in strategies], color=barcolors, width=0.76)
        ax.set(xticks=np.arange(8), xticklabels=labels, ylabel=ylabel,
               title=f'({chr(97 + 3 * si + mi)}) {scene.capitalize()} scene')
        ax.tick_params(axis='x', rotation=50)
        ax.grid(axis='y', alpha=0.18)
        if metric == 'latency_ms':
            ax.axhline(500, color='0.25', linestyle='--', linewidth=1)
            ax.set_ylim(0, 630)
        elif metric == 'decoded_fps':
            ax.set_ylim(0, 9)
        else:
            ax.set_ylim(0, 46)
fig.legend([Patch(color=c) for c in ('#176195', '#ca8745', '#2b7c5a')],
           [r'Fixed $a_0$ model', 'One-factor fixed actions', 'One-step schedule'],
           loc='lower center', bbox_to_anchor=(0.5, 0.015), ncol=3, frameon=False)
fig.savefig(RESULTS / 'reviewer2_fixed_actions.pdf')
fig.savefig(RESULTS / 'reviewer2_fixed_actions.png', dpi=200)
plt.close(fig)

header = [r'\begin{table*}[!t]', r'\centering',
          r'\caption{\hl{Matched model-based horizon comparison with beam width eight. Times are local Apple M4 Python decision times across twelve decisions, not drone measurements; quality is the specified proxy.}}',
          r'\label{tab:reviewer2_horizons}', r'\small', r'\renewcommand{\arraystretch}{1.13}',
          r'\begin{tabularx}{\textwidth}{lrrrrrX}', r'\hline',
          ' & '.join(hl(t) for t in ('Scenario', 'H', 'Images/s', 'Latency (ms)', 'Quality (dB)', 'Evaluations', 'Local median / p95 (ms)')) + r'\\', r'\hline']
for scene in ('static', 'dynamic'):
    for h in (1, 2, 3):
        r = row(scene, f'H{h}')
        fields = [scene.capitalize(), str(h), f'{float(r["decoded_fps"]):.1f}',
                  f'{float(r["latency_ms"]):.1f}', f'{float(r["psnr_y_db"]):.1f}',
                  f'{int(r["candidate_evaluations"]):,}',
                  f'{float(r["local_median_decision_ms"]):.1f} / {float(r["local_p95_decision_ms"]):.1f}']
        header.append(' & '.join(hl(t) for t in fields) + r'\\')
header += [r'\hline', r'\end{tabularx}', r'\end{table*}']
(DEST / 'reviewer2_horizon_table.tex').write_text('\n'.join(header) + '\n')

table = [r'\begin{table*}[!t]', r'\centering',
         r'\caption{\hl{Alternative fixed actions and the one-step schedule evaluated using the same reference-model parameters. S/D identify static/dynamic predictions. The 500-ms violation column counts window-mean latency violations out of twelve windows; it is not an inter-image interruption count.}}',
         r'\label{tab:reviewer2_fixed_results}', r'\label{tab:fixed_actions_revision}',
         r'\small', r'\renewcommand{\arraystretch}{1.13}',
         r'\begin{tabularx}{\textwidth}{lXXXX}', r'\hline',
         ' & '.join(hl(t) for t in ('Action', 'Images/s S / D', 'Latency S / D (ms)', 'Quality S / D (dB)', 'Violating windows S / D')) + r'\\', r'\hline']
for strategy in strategies:
    name = {'a0': r'\(a_0\)', 'H1': hl('One step'), 'drop_old': hl('Drop old')}.get(strategy, hl(strategy))
    fields = [name]
    for metric in ('decoded_fps', 'latency_ms', 'psnr_y_db'):
        fields.append(hl(' / '.join(f'{value(scene, strategy, metric):.1f}' for scene in ('static', 'dynamic'))))
    fields.append(hl(' / '.join(str(int(value(scene, strategy, 'window_latency_violations'))) for scene in ('static', 'dynamic'))))
    table.append(' & '.join(fields) + r'\\')
table += [r'\hline', r'\end{tabularx}', r'\end{table*}']
(DEST / 'reviewer2_fixed_table.tex').write_text('\n'.join(table) + '\n')
for name in ('reviewer2_horizon_results.pdf', 'reviewer2_fixed_actions.pdf'):
    shutil.copy2(RESULTS / name, DEST / name)

width4 = ROOT / 'results/reviewer2_comparisons_width4/summary.csv'
if width4.exists():
    with width4.open() as stream:
        other = list(csv.DictReader(stream))
    matched = []
    for r in ROWS:
        if r['strategy'].startswith('H'):
            r4 = next(x for x in other if (x['scenario'], x['strategy']) == (r['scenario'], r['strategy']))
            matched.append({'scenario': r['scenario'], 'strategy': r['strategy'],
                            'identical_action_sequence': r['applied_action_digest'] == r4['applied_action_digest'],
                            **{f'{m}_difference_B8_minus_B4': float(r[m]) - float(r4[m]) for m in ('decoded_fps', 'latency_ms', 'psnr_y_db')}})
    (RESULTS / 'beam_width_sensitivity.json').write_text(json.dumps(matched, indent=2) + '\n')
print('IEEE tables and two figures exported to', DEST)
