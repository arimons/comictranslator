// 글자 입히기 "첫 편집 때 자동 배치 고정"이 다른 페이지의 같은 키 값을 가져오지 않는지 확인한다(사망플래그 2권 00062 사고).
// 샌드박스 프로젝트 6쪽에서 캔버스를 연 뒤 7쪽으로 넘어가 R2 박스를 마우스로 옮기고, 저장 요청을 가로채(서버로 보내지 않음) 고정된 글을 본다.
// 실행: node proof/src/run_headless_browser_check.cjs proof/src/check_overlay_pin_current_page.js  → {"ok": true, ...}
async (page) => {
  const posts = [];
  await page.route('**/api/overlay/apply', async (route) => {
    const body = JSON.parse(route.request().postData() || '{}');
    posts.push({ image_id: body.image_id, regions: body.overlay_guidance?.regions, by_ref: body.overlay_guidance?.regions_by_ref });
    await route.abort();
  });
  await page.setViewportSize({ width: 1300, height: 900 });
  await page.goto('http://127.0.0.1:7873/');
  await page.evaluate(() => sessionStorage.setItem('comic-translator-open-workspace', JSON.stringify({ session_id: '29991231_000000_sandbox', tab: 'overlay' })));
  await page.reload();
  await page.waitForTimeout(4000);
  const cb = page.locator('label.focus-on-click input');
  if (await cb.isChecked()) await cb.uncheck();
  await page.mouse.click(620, 500); await page.keyboard.press('Escape');
  await page.keyboard.press('Backquote'); await page.waitForTimeout(1500); await page.keyboard.press('Backquote'); await page.waitForTimeout(2000);
  await page.mouse.click(620, 500); await page.keyboard.press('Escape');
  await page.keyboard.press('PageDown');
  await page.waitForTimeout(3000);
  await page.keyboard.press('Tab'); await page.keyboard.press('Tab');
  await page.waitForTimeout(500);
  await page.keyboard.press('Shift+Digit2');
  await page.waitForTimeout(800);
  const host = await page.evaluate(() => { const b = document.querySelector('#overlayStageHost').getBoundingClientRect(); return { x: b.left + b.width / 2, y: b.top + b.height / 2 }; });
  await page.mouse.move(host.x, host.y);
  await page.mouse.down();
  for (let i = 1; i <= 10; i++) await page.mouse.move(host.x + i * 4, host.y + i * 3);
  await page.mouse.up();
  await page.waitForTimeout(2500);
  const status = await page.evaluate(() => document.body.innerText.match(/상태:[^\n]*/)?.[0]);
  const pinned = posts[posts.length - 1]?.regions?.['tg:4'] || {};
  // 7쪽 R2(tg:4)를 처음 옮기면 7쪽 자신의 렌더 글이 고정돼야 한다. 6쪽 tg:4 글이 들어오면 이전 페이지 값이 섞인 것이다.
  return { ok: pinned.text_override === '어서\n용건을\n말해', status, pinned };
}
