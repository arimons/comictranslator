"""프로젝트의 글꼴 스타일 자동 판정(render_hint)을 지금 규칙으로 다시 계산한다(모델 호출 없음).

판정 규칙을 바꾼 뒤 예전에 OCR한 프로젝트에 남은 옛 판정을 고칠 때 쓴다. 바꾸기 전 integrated.json을
데이터 홈 backups/render-hints-YYYYMMDD/<프로젝트>/에 복사해 두고, 판정이 바뀐 페이지의 최종 출력을 다시 그린다.
직접 고른 글꼴 스타일(글자 입히기 수동값)은 건드리지 않는다.

사용: PYTHONPATH=. python scripts/recompute_render_hints.py <프로젝트 id>
"""
import json, shutil, sys, collections
from pathlib import Path
import app
from pipeline.font_style_analyzer import update_integrated_render_hints
if len(sys.argv) != 2:
    sys.exit(__doc__)
proj=sys.argv[1]
P=app.session_dir(proj); J=P/'work/json'
import datetime as _dt
bk=app.DATA_HOME/'backups'/f'render-hints-{_dt.date.today():%Y%m%d}'/proj; bk.mkdir(parents=True, exist_ok=True)
changed_pages=[]; before=collections.Counter(); after=collections.Counter()
data=app.load_session(proj)
for item in data['images']:
    s=item['id']; f=J/f'{s}_integrated.json'; sheet=P/f'work/sheets/{s}_indexed_sheet.jpg'; reg=J/f'{s}_regions.json'
    if not (f.exists() and sheet.exists() and reg.exists()): continue
    tg=J/f'{s}_text_groups_effective.json'
    if not tg.exists(): tg=J/f'{s}_text_groups.json'
    shutil.copy2(f, bk/f.name)
    old=[c.get('render_hint_final') or c.get('render_hint') for c in json.load(open(f)).get('clusters',[])]
    update_integrated_render_hints(str(f), str(sheet), str(reg), str(tg) if tg.exists() else None)
    new=[c.get('render_hint_final') or c.get('render_hint') for c in json.load(open(f)).get('clusters',[])]
    before.update(old); after.update(new)
    if old!=new: changed_pages.append(item)
print('pages changed', len(changed_pages)); print('before', dict(before)); print('after', dict(after))
ok=fail=0
for item in changed_pages:
    record=app.image_record(proj, Path(item['input_path']), item.get('image_sha256'))
    if not Path(record['final_jpg']).exists(): continue
    try:
        app.render_overlay_for_record(record, None); ok+=1
    except Exception as e:
        fail+=1; print('render fail', item['id'], e)
print('rerendered', ok, 'failed', fail, 'backup', bk)
