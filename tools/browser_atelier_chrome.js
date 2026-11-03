async page => {
  const button = name => page.getByRole('button',{name,exact:true});
  await page.setViewportSize({width:1440,height:1000});
  await page.reload();
  await page.locator('.startup-reveal').waitFor();
  await page.waitForFunction(() => Number(getComputedStyle(document.querySelector('.startup-composition p')).opacity) > .95);
  await page.screenshot({path:'output/playwright/atelier-startup.png'});
  await page.keyboard.press('Escape');
  await page.locator('.startup-reveal').waitFor({state:'detached'});
  if (await page.locator('[inert]').count()) throw Error('startup left application inert');
  await button('开发配对').click();
  await page.getByLabel('回环地址').fill('http://127.0.0.1:53631');
  await page.getByLabel('临时会话').fill('fixture-author-browser');
  await button('连接').click();
  await page.locator('.application-bar').waitFor();
  const menu = page.locator('.application-menu');
  for (const name of ['我的账号','消息与帮助','软件更新','隐私与反馈']) {
    if (!await menu.evaluate(el=>el.open)) await menu.locator(':scope > summary').click();
    await button(name).click();
    await page.locator('dialog[open]').waitFor();
    await page.keyboard.press('Escape');
    await page.locator('dialog[open]').waitFor({state:'detached'});
    if (!await menu.evaluate(el=>el.open)) throw Error('Escape closed parent menu prematurely');
    await page.keyboard.press('Escape');
    if (await menu.evaluate(el=>el.open)) throw Error('menu did not dismiss');
  }
  await button('资料柜').click();
  await button('关闭资料柜').waitFor();
  await page.screenshot({path:'output/playwright/atelier-storage.png'});
  await button('关闭资料柜').click();
  await button('平面陈列').click();
  await button('立体陈列').waitFor();
  await button('立体陈列').click();
  await page.locator('.scene-stage canvas').waitFor();
  await page.setViewportSize({width:900,height:680});
  if (await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1)) throw Error('library overflow at minimum native size');
  return {startup_escape:true,modal_escape:true,storage_entry:true,flat_and_3d:true,native_minimum_width:true};
}
