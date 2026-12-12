'use strict';

const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { NAME, CanvasService } = require('../distribution/macos/electron/service');

function serviceWithResponse(t, payload) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'canvas-service-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const service = new CanvasService(path.join(root, 'resources'), root);
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(options.redirect, 'error');
    assert.ok(url.startsWith('http://127.0.0.1:18766/api/'));
    const json = JSON.stringify(payload(service));
    return new Response(json, { headers: { 'content-length': String(Buffer.byteLength(json)) } });
  });
  return service;
}

test('Mac reuses a matching browser service without starting or stopping its process', async t => {
  const service = serviceWithResponse(t, s => ({ app: NAME, instance: s.instance }));
  await service.start(assert.fail);
  assert.equal(service.child, undefined);
  service.stop();
  assert.equal(fs.existsSync(service.log), false);
});

test('Mac refuses a local service for another workspace', async t => {
  const service = serviceWithResponse(t, () => ({ app: NAME, instance: 'another' }));
  await assert.rejects(service.start(assert.fail), /端口/);
  assert.equal(service.child, undefined);
});

test('Mac treats a missing running count as unknown, never as an idle workspace', async t => {
  const service = serviceWithResponse(t, () => ({}));
  await assert.rejects(service.activity(), /任务状态/);
});
