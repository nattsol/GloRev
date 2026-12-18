#!/usr/bin/env python3
"""Print what each step of a build cost: wall time, CPU time, largest process, container memory, disk.
usage: build-report.py <work folder>   (reads <work>/state/times.tsv, mem-*.tsv, disk.tsv)"""
import os, sys
st = os.path.join(sys.argv[1], 'state')
rows = [l.rstrip('\n').split('\t') for l in open(os.path.join(st, 'times.tsv'))]
last = {}
for r in rows:
    last[r[0]] = r            # a step run twice: keep its last run
print(f'{"step":10s} {"wall":>9s} {"cpu":>9s} {"largest process":>16s}')
tw = tc = 0
for name, r in last.items():
    wall, user, sys_, rss = float(r[3]), float(r[4]), float(r[5]), int(r[6])
    tw += wall; tc += user + sys_
    print(f'{name:10s} {wall/60:8.1f}m {(user+sys_)/60:8.1f}m {rss/1048576:14.1f} GB')
print(f'{"total":10s} {tw/60:8.1f}m {tc/60:8.1f}m')
for f in sorted(os.listdir(st)):
    if f.startswith('mem-'):
        v = open(os.path.join(st, f)).read().split()
        print(f'container memory, phase {f[4:-4]}: programs {int(v[1])/1024:.1f} GB at most; with file cache {int(v[3])/1024:.1f} GB')
disk = {}
for l in open(os.path.join(st, 'disk.tsv')):
    step, kb, path = l.rstrip('\n').split('\t')
    disk[os.path.basename(path)] = max(disk.get(os.path.basename(path), 0), int(kb))
print('disk at most: ' + ', '.join(f'{k} {v/1048576:.1f} GB' for k, v in disk.items()) + f'; total {sum(disk.values())/1048576:.1f} GB')
