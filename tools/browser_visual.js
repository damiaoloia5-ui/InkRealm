async (page) => {
  // Run after browser_smoke.js on the isolated local fixture.
  const button = name => page.getByRole('button', {name, exact:true});
  const editor = page.getByRole('textbox', {name:'小说正文'});
  await page.setViewportSize({width:1440,height:1000});
  await button('立体陈列').click();
  await button('已减少动效').click();
  await page.waitForFunction(() => {
    const gl=document.querySelector('canvas')?.getContext('webgl2');
    return gl && gl.getParameter(gl.CURRENT_PROGRAM);
  });
  const lost = await page.locator('canvas').evaluate(canvas => {
    const extension = canvas.getContext('webgl2')?.getExtension('WEBGL_lose_context');
    if (!extension) return false;
    extension.loseContext();
    return true;
  });
  if (!lost) throw new Error('context loss extension unavailable');
  await page.getByText('立体场景暂不可用，作品仍可打开。',{exact:true}).waitFor();
  await button('进入写作室').click();
  await page.getByText('已保存到本机',{exact:true}).waitFor();
  const expected = await editor.inputValue();
  await button('视觉与阅读设置').click();
  await page.getByLabel('阅读纸面').selectOption('dark');
  await page.getByRole('slider', {name:'正文字号'}).fill('24');
  await page.getByLabel('动态效果').selectOption('system');
  await page.emulateMedia({reducedMotion:'reduce'});
  await page.waitForFunction(() => document.querySelector('.app-shell').dataset.reduced === 'true');
  await page.emulateMedia({reducedMotion:'no-preference'});
  await page.waitForFunction(() => document.querySelector('.app-shell').dataset.reduced === 'false');
  await button('关闭视觉设置').focus();
  await page.keyboard.press('Shift+Tab');
  if(!await button('恢复默认').evaluate(el => el === document.activeElement)) throw new Error('modal focus escaped');
  await page.keyboard.press('Escape');
  if(!await button('视觉与阅读设置').evaluate(el => el === document.activeElement)) throw new Error('modal focus not restored');
  const appearance = await editor.evaluate(el => ({font:getComputedStyle(el).fontSize, color:getComputedStyle(el).color}));
  if(appearance.font !== '24px' || appearance.color !== 'rgb(230, 223, 209)') throw new Error('reading style not applied');
  if(await editor.inputValue() !== expected) throw new Error('preferences changed prose');
  await page.screenshot({path:'output/playwright/reading-dark.png',fullPage:true});
  await button('返回书库').click();
  if(!await button('进入写作室').evaluate(el => el === document.activeElement)) throw new Error('library focus not restored');
  await button('立体陈列').click(); // Retry the context-loss fallback.
  await page.locator('canvas').waitFor();
  await button('进入写作室').click();
  await button('取消转场（Esc）').waitFor();
  await page.keyboard.press('Escape');
  await page.waitForTimeout(850); // Longer than the transition timer: detect late navigation.
  if(await editor.count()) throw new Error('cancelled transition navigated');
  await button('进入写作室').click();
  await button('进入写作室').click();
  await editor.waitFor();
  await page.getByText('已保存到本机',{exact:true}).waitFor();
  if(await editor.inputValue() !== expected) throw new Error('repeated transition lost draft');
  await button('返回书库').click();
  await page.locator('canvas').waitFor();
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', {configurable:true, value:true});
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await page.locator('canvas').waitFor({state:'detached'});
  await page.evaluate(() => {
    delete document.hidden;
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await page.locator('canvas').waitFor();
  await page.reload();
  await button('视觉与阅读设置').click();
  if(await page.getByLabel('阅读纸面').inputValue() !== 'dark' || await page.getByRole('slider', {name:'正文字号'}).inputValue() !== '24') throw new Error('preferences not persisted');
  await page.getByLabel('陈列画质').selectOption('flat');
  await button('关闭视觉设置').click();
  await page.locator('canvas').waitFor({state:'detached'});
  await page.setViewportSize({width:720,height:500}); // Compact layout, not a native DPI test.
  await button('视觉与阅读设置').click();
  if(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)) throw new Error('compact settings overflow');
  await button('恢复默认').scrollIntoViewIfNeeded();
  await page.screenshot({path:'output/playwright/visual-settings-compact.png',fullPage:true});
  await button('关闭视觉设置').click();
  await page.evaluate(() => localStorage.setItem('inkrealm.visual.v1', '{broken'));
  await page.reload();
  await button('视觉与阅读设置').click();
  if(await page.getByLabel('阅读纸面').inputValue() !== 'paper') throw new Error('corrupt preference not defaulted');
  await page.evaluate(() => { Storage.prototype.setItem = () => { throw new DOMException('fixture blocked', 'SecurityError'); }; });
  await page.getByLabel('阅读纸面').selectOption('dark');
  await page.getByText('此浏览器无法保存偏好，设置仅在当前窗口有效。',{exact:true}).waitFor();
  await page.reload(); // Restore the overridden prototype.
  return {passed:['reading theme and font','system motion changes','focus trap and restoration','prose unchanged','transition cancel','repeat transition','hidden scene release and restore','reload persistence','flat quality','compact settings','corrupt storage recovery','blocked storage notice'],visibility:'synthetic event',nativeDPI:false};
}
