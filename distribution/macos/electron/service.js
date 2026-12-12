'use strict';

const { spawn } = require('node:child_process');
const { createHash } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { setTimeout: sleep } = require('node:timers/promises');

const NAME = 'Juu Studio Canvas';
const PORT = 18766;

function identity(directory) {
  // Same path and digest as server.py. An open port alone is not sufficient.
  return createHash('sha256').update(fs.realpathSync(directory)).digest('hex').slice(0, 24);
}

async function status(url) {
  const response = await fetch(url, { redirect: 'error', signal: AbortSignal.timeout(1800) });
  const length = Number(response.headers.get('content-length'));
  if (!response.ok || !length || length > 1024) {
    await response.body?.cancel();
    throw new Error('画布服务的响应异常。');
  }
  return response.json();
}

class CanvasService {
  constructor(resources, support, port = PORT) {
    this.url = 'http://127.0.0.1:' + port + '/';
    this.port = port;
    this.support = support;
    this.data = path.join(support, '工程数据');
    this.log = path.join(support, '桌面启动日志.txt');
    this.resources = resources;
    fs.mkdirSync(this.data, { recursive: true, mode: 0o700 });
    this.instance = identity(this.data);
  }

  async available() {
    try {
      const health = await status(this.url + 'api/health');
      if (health.app !== NAME || health.instance !== this.instance) {
        throw new Error('本机端口 ' + this.port + ' 正被其他服务占用。请关闭占用端口的服务后再试。');
      }
      return true;
    } catch (error) {
      if (error.cause?.code === 'ECONNREFUSED') return false;
      throw error;
    }
  }

  async activity() {
    const { running } = await status(this.url + 'api/activity');
    if (!Number.isSafeInteger(running) || running < 0) throw new Error('无法确定后台任务状态。');
    return running;
  }

  async start(onUnexpectedExit) {
    // The older browser launcher may still own the same workspace.
    if (await this.available()) return;
    const arch = process.arch === 'arm64' ? 'arm64' : 'x86_64';
    const exe = path.join(this.resources, 'runtime-' + arch, 'bin/python3');
    const script = path.join(this.resources, 'canvas', 'canvas_update.py');
    const args = ['-E', '-s', '-B', '-u', script, '--blank', '--port', String(this.port),
      '--data-dir', this.data];
    const search = [process.env.PATH || '/usr/bin:/bin', path.join(require('node:os').homedir(), '.local/bin'),
      '/opt/homebrew/bin', '/usr/local/bin'];
    const fd = fs.openSync(this.log, 'w', 0o600);
    try {
      this.child = spawn(exe, args, {
        stdio: ['ignore', fd, fd], cwd: this.support,
        env: { ...process.env, PATH: search.join(':') }
      });
    } finally {
      fs.closeSync(fd);
    }
    const child = this.child;
    let error, ready = false;
    child.once('error', cause => { error = cause; });
    child.once('exit', () => {
      if (this.child !== child) return;
      this.child = null;
      if (ready && child.exitCode !== 0) onUnexpectedExit();
    });
    // The update check can take 15 seconds on an offline connection.
    const deadline = Date.now() + 35000;
    while (Date.now() < deadline) {
      if (error) throw error;
      if (await this.available()) {
        ready = true;
        return;
      }
      if (!this.child) break;
      await sleep(150);
    }
    throw new Error('画布服务未能完成启动。请检查是否有其他版本正在使用工程目录。');
  }

  stop() {
    const child = this.child;
    this.child = null;
    if (child?.pid && child.exitCode === null) child.kill('SIGTERM');
  }
}

module.exports = { NAME, PORT, CanvasService, identity };
