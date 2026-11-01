async (page) => {
  // Real isolated engine; only native-window IPC and composition events are simulated.
  const button = name => page.getByRole('button', {name, exact:true});
  const checks = [];
  await button('开发配对').click();
  await page.getByLabel('回环地址').fill('http://127.0.0.1:50591');
  await page.getByLabel('临时会话').fill('fixture-session-browser-only');
  await button('连接').click();
  await page.getByText('本地引擎已连接', {exact:true}).waitFor();
  await page.evaluate(async () => {
    const {mockIPC, mockWindows} = await import('/node_modules/@tauri-apps/api/mocks.js');
    window.auditDestroyCount = 0;
    mockIPC(command => {
      if (command === 'plugin:window|destroy') window.auditDestroyCount++;
      else throw new Error('Unexpected native command: ' + command);
    }, {shouldMockEvents:true});
    mockWindows('main');
    window.isTauri = true;
  });
  const close = () => page.evaluate(async () => {
    const {emit} = await import('/node_modules/@tauri-apps/api/event.js');
    await emit('tauri://close-requested', {});
  });
  const workspaceReady = page.waitForResponse(response => response.url().endsWith('/workspace/status'));
  await button('正式创作室').click();
  const workspace = await (await workspaceReady).json();
  if (workspace.state !== 'ready') await button('建立作品资料库').click();
  const title = '输入保护回归 ' + Date.now();
  await page.getByLabel('新作品书名').fill(title);
  await button('建立作品').click();
  await button('＋ 新建章节').click();
  await button('编辑正式稿的副本').click();
  const editor = page.getByRole('textbox', {name:'章节正文', exact:true});
  await editor.dispatchEvent('keyup', {key:'n', bubbles:true});
  if (!await button('保存草稿').isDisabled()) throw new Error('floating candidate is not protected');
  await close();
  await page.getByText('已拦截关闭。请完成输入并保存、结束运行后再关闭窗口。', {exact:true}).waitFor();
  if (await page.getByRole('alert').count()) throw new Error('close notice incorrectly classified as save failure');
  await editor.dispatchEvent('keyup', {key:'Escape', bubbles:true});
  const content = '取消候选后继续输入，关闭提醒不能阻止自动保存。🙂';
  await editor.fill(content);
  await page.getByRole('status').filter({hasText:'已持久保存'}).waitFor();
  if (await editor.inputValue() !== content) throw new Error('cancel changed author text');
  checks.push('floating candidate close intercepted; cancel then edit autosaves');
  await button('草稿 · 序号 1 保留的编辑快照').click();
  await page.getByText('已读取持久草稿，可继续编辑或恢复为候选。', {exact:true}).waitFor();
  if (await editor.inputValue() !== content) throw new Error('new saved draft missing from recovery list');
  await editor.focus();
  await editor.dispatchEvent('keyup', {key:'n', bubbles:true});
  await close();
  await page.keyboard.press('Escape');
  if (await editor.inputValue() !== content || await button('保存草稿').isDisabled()) throw new Error('focused Escape changed existing prose or failed to unlock');

  let lost = true;
  const packets = [];
  await page.route('**/workspace/studio/projects/*/chapters/*/drafts/*', async route => {
    if (route.request().method() !== 'PUT') return route.continue();
    packets.push(route.request().postDataJSON());
    if (lost) {lost=false; await route.fetch(); await route.abort('failed');}
    else await route.continue();
  });
  const changed = content + '\n丢失回执仍需明确重试。';
  await editor.fill(changed);
  await page.getByRole('alert').filter({hasText:'当前输入保留'}).waitFor();
  await page.waitForTimeout(1600); // exceed autosave interval: genuine failure must stay paused
  if (packets.length !== 1 || await editor.inputValue() !== changed) throw new Error('save error retried automatically or lost input');
  await button('保存草稿').click();
  await page.getByRole('status').filter({hasText:'已持久保存'}).waitFor();
  if (packets.length !== 2 || JSON.stringify(packets[0]) !== JSON.stringify(packets[1])) throw new Error('retry did not preserve exact packet');
  await page.unroute('**/workspace/studio/projects/*/chapters/*/drafts/*');
  checks.push('genuine lost ACK pauses autosave, preserves text and retries identical packet');
  await button('草稿 · 序号 2 保留的编辑快照').click();
  await page.getByText('已读取持久草稿，可继续编辑或恢复为候选。', {exact:true}).waitFor();
  if (await editor.inputValue() !== changed) throw new Error('recovery list opened stale text after saving');
  checks.push('new and existing recovery entries track latest acknowledged text and sequence');

  await button('返回书库').click();
  await button('灵感与规划').click();
  await button(title).click();
  const promise = page.getByLabel('为谁写这个故事');
  await promise.focus();
  await promise.dispatchEvent('keyup', {key:'n', bubbles:true});
  for (const name of ['结构','连读','保存为候选','返回书库']) {
    if (!await button(name).isDisabled()) throw new Error(name + ' bypasses composition guard');
  }
  for (const [role,name] of [['combobox','按卷或事件弧筛选'],['spinbutton','章纲页码（每页二十章）']]) {
    if (!await page.getByRole(role, {name, exact:true}).isDisabled()) throw new Error(name + ' can unmount composing chapter');
  }
  await close();
  await page.getByText('已拦截关闭。请完成输入，保存候选或放弃本次修改后再关闭墨境。', {exact:true}).waitFor();
  if (await button('刷新版本状态（保留输入）').count()) throw new Error('close notice incorrectly requests version recovery');
  // Clicking a disabled view control must not suspend the native IME by blurring.
  const pointerDefault = await button('连读').evaluate(element => element.dispatchEvent(new PointerEvent('pointerdown', {bubbles:true,cancelable:true})));
  if (pointerDefault) throw new Error('disabled view pointerdown can steal IME focus');
  if (!await promise.evaluate(element => document.activeElement === element)) throw new Error('disabled view control blurred composing input');
  // If focus is lost by other means, refocus first; never claim native cancellation
  // when Escape was delivered to body (Sogou retains that suspended buffer).
  await promise.focus();
  await promise.evaluate(element => element.blur());
  if (!await page.evaluate(() => document.activeElement === document.body)) throw new Error('test did not reproduce body focus');
  await page.keyboard.press('Escape');
  if (!await promise.evaluate(element => document.activeElement === element) || !await button('连读').isDisabled()) throw new Error('off-input Escape falsely cancelled suspended IME');
  await page.keyboard.press('Escape');
  if (await button('连读').isDisabled() || await button('返回书库').isDisabled()) throw new Error('off-input Escape leaves planning locked');
  await button('连读').click();
  await page.locator('.planning-reading').waitFor();
  await button('结构').click();
  if (await promise.inputValue() !== '') throw new Error('cancelled candidate was committed');
  checks.push('planning views protect IME focus; off-input Escape refocuses before explicit cancellation');
  await promise.dispatchEvent('compositionstart');
  if (!await button('连读').isDisabled()) throw new Error('native composition allows view switch');
  await promise.dispatchEvent('compositionend');
  if (await button('连读').isDisabled()) throw new Error('native composition end failed to unlock');
  if (await page.evaluate(() => window.auditDestroyCount) !== 0) throw new Error('guard allowed native window destruction');
  checks.push('standard composition also protects views and releases on completion');
  return {checks, real_model_used:false, native_events_simulated:true};
}
