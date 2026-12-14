#!/usr/bin/env python3
"""Regenerate the 4-bit LVGL font. Run in this directory with fonttools 4.59.2 and npm ci."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

import fontTools
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

ROOT = Path(__file__).resolve().parent
URL = 'https://raw.githubusercontent.com/google/fonts/8b0a1d0f5983c89bc2b93f1b5fb55f9e252744b5/ofl/notosans/'
NAME = 'hermes_caption_24'
EXTRA = 'ЁёҐґІіЇїЄєЎў«»‐‑‒–—„“”‘’…•№₾₽€₴₺₸₿°±×÷−½™©®‼\u00a0\u202f\u2009'
POINTS = set(range(32,127)) | set(range(0x410,0x450)) | set(map(ord,EXTRA))

def source(name, sha, tmp):
    path = ROOT / name
    if not path.exists():
        path = tmp / name
        subprocess.run(['curl','-fsSL','--retry','2','--max-time','60',URL+name,'-o',str(path)], check=True)
    if hashlib.sha256(path.read_bytes()).hexdigest()!=sha:
        raise ValueError('Unexpected source digest: '+name)
    return path

def generate(tmp):
    if fontTools.__version__!='4.59.2':
        raise ValueError('Use fonttools==4.59.2')
    if json.loads((ROOT/'node_modules/lv_font_conv/package.json').read_text())['version']!='1.5.3':
        raise ValueError('Use lv_font_conv@1.5.3')
    font = source('NotoSans%5Bwdth,wght%5D.ttf','bfb7bb691513f12e734dc346c03a03f784912432d7e3fa8e56efcf906fe86b3d',tmp)
    license_file = source('OFL.txt','cee9892f9f0cc8fe882c9e9537ee6a89621d86ee7ceaf70b02e2b2b1c25c061a',tmp)
    f = TTFont(font,recalcTimestamp=False)
    missing = POINTS-set(f.getBestCmap())
    if missing:
        raise ValueError(sorted(missing))
    static = instantiateVariableFont(f,{'wght':600,'wdth':92},optimize=True)
    static.save(tmp/'caption.ttf')
    subprocess.run([str(ROOT/'node_modules/.bin/lv_font_conv'),'--size','24','--bpp','4',
                    '--font','caption.ttf','-r','0x20-0x7E,0x410-0x44F','--symbols',EXTRA,
                    '--format','lvgl','--lv-include','lvgl.h','--no-compress',
                    '--lv-font-name',NAME,'-o',NAME+'.c'],check=True,cwd=tmp)
    c = (tmp/(NAME+'.c')).read_text(encoding='utf8')
    emitted = {int(h,16) for h in re.findall(r'/\* U\+([0-9A-Fa-f]+) ',c)}
    if emitted != POINTS:
        raise ValueError('Unexpected glyphs: '+str(sorted(POINTS^emitted)))
    notice = ('/* Derived from Noto Sans 2.015, weight 600, width 92.\n'
              ' * Copyright 2022 The Noto Project Authors (https://github.com/notofonts/latin-greek-cyrillic)\n'
              ' * Licensed under the SIL Open Font License, Version 1.1. See OFL.txt.\n */\n')
    if license_file.parent != ROOT:
        (ROOT/'OFL.txt').write_bytes(license_file.read_bytes())
    out = ROOT/(NAME+'.c')
    out.write_text(notice+c,encoding='utf8')
    print(len(emitted), 'glyphs, sha256:',hashlib.sha256(out.read_bytes()).hexdigest())

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        generate(Path(tmp))
