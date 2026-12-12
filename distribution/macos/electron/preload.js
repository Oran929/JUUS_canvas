'use strict';

// Only the menu sends messages. No renderer API, Node handles or paths are exposed.
const { ipcRenderer } = require('electron');

if (location.protocol === 'http:' && location.hostname === '127.0.0.1') {
  window.addEventListener('DOMContentLoaded', () => {
    const style = document.createElement('style');
    style.textContent = `
      body::before {
        content: ""; position: fixed; top: 0; left: 0; right: 0; height: 18px;
        z-index: 30; -webkit-app-region: drag;
      }
      .floating-brand, .project-menu, .reference-prompt-card { left: 100px }
      .floating-brand { max-width: calc(100vw - 130px) }
      .brand-mark, .brand-name, .inspector-title { -webkit-app-region: drag; user-select: none }
      .project-tag { min-width: 36px }
      @media (max-width: 965px) {
        body[data-agent-open="true"] .floating-brand { max-width: calc(100vw - 534px) }
        body[data-agent-open="true"] .brand-name { display: none }
      }
    `;
    document.head.appendChild(style);
    const title = document.getElementById('projectTitle');
    const label = () => { document.title = title.textContent + ' — Juu Studio Canvas'; };
    new MutationObserver(label).observe(title, { childList: true, characterData: true, subtree: true });
    label();
  });
  ipcRenderer.on('canvas-menu', (_event, command) => {
    const click = id => document.getElementById(id)?.click();
    if (document.querySelector('#designDialog[open]') && ['deUndo', 'deRedo'].includes(command)) return click(command);
    if (document.querySelector('dialog[open]')) return;
    if (command === 'new') {
      if (document.getElementById('projectMenu').hidden) click('projectMenuBtn');
      if (document.getElementById('newProjectForm').hidden) click('newProjectBtn');
      else document.getElementById('newProjectInput').focus();
    } else if (command === 'agent') {
      click(document.body.dataset.agentOpen === 'true' ? 'closeAgent' : 'agentToggle');
    } else if (['zoomIn', 'zoomOut', 'fit', 'history', 'undoSketch', 'newDesignBtn', 'blenderBtn'].includes(command)) {
      click(command);
    }
  });
}
