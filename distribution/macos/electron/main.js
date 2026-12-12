'use strict';

const { app, BrowserWindow, dialog, Menu, nativeTheme, screen, session, shell } = require('electron');
const fs = require('node:fs');
const path = require('node:path');
const { NAME, PORT, CanvasService } = require('./service');

// Integration tests use their own projects, browser storage, update source and port.
const testDir = process.env.JUU_CANVAS_TEST_DIR;
const support = testDir ? path.resolve(testDir) : path.join(app.getPath('appData'), NAME);
const profile = path.join(support, 'Desktop');
const placement = path.join(profile, 'window.json');
fs.mkdirSync(profile, { recursive: true, mode: 0o700 });
app.setName(NAME);
app.setPath('userData', profile);
app.setPath('sessionData', profile);
app.enableSandbox();

let win, service, watching, checkingQuit = false, quitting = false, ready = false;

function show() {
  if (!win || win.isDestroyed()) return;
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
}

function windowBounds() {
  try {
    const { x, y, width, height } = JSON.parse(fs.readFileSync(placement, 'utf8'));
    if ([x, y, width, height].every(Number.isInteger) && width >= 800 && height >= 560 &&
        screen.getAllDisplays().some(({ workArea: a }) =>
          y >= a.y && y < a.y + a.height - 80 && x + width > a.x + 120 && x < a.x + a.width - 120)) {
      return { x, y, width, height };
    }
  } catch { /* First launch or no usable saved position. */ }
  const { width, height } = screen.getPrimaryDisplay().workArea;
  return { width: Math.min(1480, width - 60), height: Math.min(960, height - 60) };
}

function saveBounds() {
  if (!win || win.isDestroyed() || win.isFullScreen() || win.isMinimized()) return;
  try { fs.writeFileSync(placement, JSON.stringify(win.getNormalBounds()), { mode: 0o600 }); }
  catch (error) { console.warn(error.message); }
}

function undo(redo = false) {
  if (!ready) return;
  const contents = win.webContents;
  contents.executeJavaScript(`
    (() => {
      if (document.querySelector('input[type=text]:focus, input:not([type]):focus, textarea:focus, [contenteditable]:focus')) return;
      if (document.querySelector('#designDialog[open]')) return "design";
      if (!document.querySelector('dialog[open],input:focus') && document.getElementById('sketchRow')?.hidden === false) return "sketch";
    })()
  `).then(mode => {
    if (mode === 'design') contents.send('canvas-menu', redo ? 'deRedo' : 'deUndo');
    else if (redo) contents.redo();
    else if (mode === 'sketch') contents.send('canvas-menu', 'undoSketch');
    else contents.undo();
  }).catch(console.warn);
}

function menu() {
  const command = (label, accelerator, action) => ({
    label, accelerator, click() {
      show();
      if (ready) win.webContents.send('canvas-menu', action);
    }
  });
  const picker = (label, accelerator, input) => ({
    label, accelerator, click() {
      show();
      // The system file picker requires an explicit user gesture.
      if (ready) win.webContents.executeJavaScript(
        'if (!document.querySelector("dialog[open]")) document.getElementById(' + JSON.stringify(input) + ')?.click()', true
      ).catch(console.warn);
    }
  });
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: NAME, submenu: [
      { role: 'about', label: '关于 ' + NAME }, { type: 'separator' },
      { role: 'hide', label: '隐藏画布' }, { role: 'hideOthers', label: '隐藏其他应用' },
      { role: 'unhide', label: '全部显示' }, { type: 'separator' },
      { role: 'quit', label: '退出画布' }
    ] },
    { label: '文件', submenu: [
      command('新建项目…', 'Cmd+N', 'new'),
      picker('导入图片…', 'Cmd+I', 'uploadImageInput'),
      picker('导入 3D 模型…', 'Cmd+Shift+I', 'uploadModelInput'),
      command('Blender 工坊…', 'Cmd+Shift+B', 'blenderBtn'),
      command('新建参数化模型…', 'Cmd+Shift+M', 'newDesignBtn'),
      { type: 'separator' },
      { label: '在访达中显示工程目录', click: () => shell.showItemInFolder(service.data) },
      { label: '在浏览器中打开画布', click: async () => {
        if (ready && await service.available().catch(() => false)) await shell.openExternal(service.url);
      } },
      { type: 'separator' },
      { label: '关闭窗口', accelerator: 'Cmd+W', click: () => win.close() }
    ] },
    { label: '编辑', submenu: [
      { label: '撤销', accelerator: 'Cmd+Z', click: () => undo() },
      { label: '重做', accelerator: 'Cmd+Shift+Z', click: () => undo(true) }, { type: 'separator' },
      { role: 'cut', label: '剪切' }, { role: 'copy', label: '复制' }, { role: 'paste', label: '粘贴' },
      { role: 'selectAll', label: '全选' }
    ] },
    { label: '画布', submenu: [
      command('放大', 'Cmd+=', 'zoomIn'), command('缩小', 'Cmd+-', 'zoomOut'),
      command('适应画布', 'Cmd+0', 'fit'), { type: 'separator' },
      command('显示或收起 Agent', 'Cmd+K', 'agent'), command('版本记录', 'Cmd+Shift+H', 'history')
    ] },
    { label: '窗口', role: 'windowMenu', submenu: [
      { label: '打开画布', accelerator: 'Cmd+O', click: show },
      { role: 'minimize', label: '最小化' }, { role: 'zoom', label: '缩放窗口' },
      { role: 'togglefullscreen', label: '切换全屏幕' }
    ] },
    { label: '帮助', submenu: [
      { label: '在访达中显示启动日志', click: () => shell.showItemInFolder(service.log) }
    ] }
  ]));
}

function configureSession() {
  const ses = session.defaultSession;
  const allow = (contents, permission) => permission === 'clipboard-sanitized-write' &&
    contents === win?.webContents && contents.getURL().startsWith(service.url);
  ses.setPermissionRequestHandler((contents, permission, callback) => callback(allow(contents, permission)));
  ses.setPermissionCheckHandler(allow);
  ses.webRequest.onHeadersReceived({ urls: [service.url + '*'] }, (details, callback) => {
    const responseHeaders = details.responseHeaders || {};
    if (details.resourceType === 'mainFrame') {
      // GLTFLoader fetches the in-memory blobs of textures embedded in GLBs.
      responseHeaders['Content-Security-Policy'] = [
        "default-src 'self'; connect-src 'self' blob:; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; object-src 'none'; base-uri 'none'; frame-src 'none'; form-action 'none'"
      ];
    }
    callback({ responseHeaders });
  });
  ses.on('will-download', (event, item) => {
    if (![service.url, 'blob:' + service.url].some(prefix => item.getURL().startsWith(prefix))) {
      event.preventDefault();
      return;
    }
    item.setSaveDialogOptions({ title: '保存画布文件', defaultPath: path.basename(item.getFilename()) });
  });
}

function createWindow() {
  nativeTheme.themeSource = 'dark';
  win = new BrowserWindow({
    ...windowBounds(), minWidth: 800, minHeight: 560,
    show: false, backgroundColor: '#000000', title: NAME,
    titleBarStyle: 'hidden', trafficLightPosition: { x: 20, y: 33 },
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      nodeIntegration: false, sandbox: true, contextIsolation: true, webSecurity: true,
      navigateOnDragDrop: false
    }
  });
  const contents = win.webContents;
  contents.setWindowOpenHandler(() => ({ action: 'deny' }));
  contents.on('will-navigate', event => event.preventDefault());
  contents.on('will-redirect', event => event.preventDefault());
  contents.on('will-attach-webview', event => event.preventDefault());
  // macOS may consume Cmd+Z as a native text-editing command before JS sees it.
  contents.on('before-input-event', (event, input) => {
    if (input.type === 'keyDown' && input.meta && !input.alt && !input.control &&
        !input.isComposing && input.key.toLowerCase() === 'z') {
      event.preventDefault();
      undo(input.shift);
    }
  });
  contents.on('render-process-gone', (_event, details) => {
    if (quitting || details.reason === 'clean-exit') return;
    if (!ready) return fail(new Error('画布窗口未能完成启动。'));
    // The Python worker can still finish a generation after a renderer crash.
    dialog.showMessageBox(win, {
      message: '画布窗口意外关闭，后台任务仍在运行。', buttons: ['重新打开画布', '退出画布'],
      defaultId: 0, cancelId: 0
    }).then(({ response }) => {
      if (response === 1) app.quit();
      else if (!quitting) win.loadURL(service.url).catch(fail);
    });
  });
  win.on('close', event => {
    if (quitting) return;
    // Keep forms, in-memory edits and any background generations alive.
    event.preventDefault();
    saveBounds();
    win.hide();
  });
  win.once('ready-to-show', show);
}

async function start() {
  service = new CanvasService(process.resourcesPath, support, testDir ? 28766 : PORT);
  configureSession();
  createWindow();
  menu();
  await win.loadFile(path.join(__dirname, 'loading.html'));
  const lost = () => fail(new Error('本机画布服务意外停止。'));
  await service.start(lost);
  if (quitting) return;
  await win.loadURL(service.url);
  ready = true;
  // If the old launcher was open first, keep its service and take over only
  // after it has quit. Never terminate a server started by another app.
  if (!service.child) {
    watching = setInterval(async () => {
      try {
        if (await service.available() || quitting) return;
        clearInterval(watching);
        await service.start(lost);
      } catch (error) { fail(error); }
    }, 3000);
  }
}

function fail(error) {
  if (quitting) return;
  quitting = true;
  clearInterval(watching);
  dialog.showErrorBox('画布暂时无法打开', error.message + (service ? '\n启动日志见 ' + service.log : ''));
  app.quit();
}

async function allowQuit() {
  const pending = service.child ? await service.activity().catch(() => null) : 0;
  const editing = await Promise.race([
    win.webContents.executeJavaScript(
      'Boolean(document.querySelector("body[data-agent-busy=true], dialog[open], #newProjectForm:not([hidden]), #projectTitleInput:not([hidden])"))'
    ).catch(() => true),
    new Promise(resolve => setTimeout(() => resolve(true), 1500))
  ]);
  if (pending === 0 && !editing) return true;
  show();
  const message = pending === null ? '无法确认后台任务是否已结束。'
    : pending ? '还有 ' + pending + ' 个对话、出图或建模任务正在运行。' : '画布可能还有未保存的编辑或正在发送的任务。';
  const answer = await dialog.showMessageBox(win, {
    type: 'warning', buttons: ['继续使用', '退出画布'], defaultId: 0, cancelId: 0,
    message, detail: '退出可能中断任务或丢失未保存的编辑。只需暂时离开时，可按 ⌘W 关闭窗口。'
  });
  return answer.response === 1;
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('open-url', (event, url) => {
    event.preventDefault();
    if (url === 'juustudio-canvas://open') show();
  });
  app.on('second-instance', show);
  app.on('activate', show);
  app.on('before-quit', event => {
    if (quitting || !ready || !win || win.isDestroyed()) { quitting = true; return; }
    event.preventDefault();
    if (checkingQuit) return;
    checkingQuit = true;
    allowQuit().then(approved => {
      if (approved) {
        quitting = true;
        saveBounds();
        app.quit();
      }
    }).catch(fail).finally(() => { checkingQuit = false; });
  });
  app.on('will-quit', () => {
    clearInterval(watching);
    service?.stop();
  });
  app.whenReady().then(start).catch(fail);
}
