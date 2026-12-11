(() => {
  'use strict';

  const CARD = { width: 286, height: 366, taskHeight: 104, gapX: 54, gapY: 76 };
  const NS = 'http://www.w3.org/2000/svg';
  const clamp = (n, min, max) => Math.min(max, Math.max(min, n));
  const element = (tag, cls, text) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text != null) el.textContent = text;
    return el;
  };
  function svg(tag, attrs) {
    const el = document.createElementNS(NS, tag);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    return el;
  }
  const icons = {
    base: 'M3 3.5 11.5 8 7.5 9.1 6.5 13z',
    mark: 'M6 2H3v3m7-3h3v3M3 10v3h3m7-3v3h-3',
    check: 'm3 8 3 3 7-7',
    arrow: 'M3 8h9m-4-4 4 4-4 4',
    sparkle: 'M8 2c.45 2.9 1.7 4.15 4.6 4.6-2.9.45-4.15 1.7-4.6 4.6-.45-2.9-1.7-4.15-4.6-4.6 2.9-.45 4.15-1.7 4.6-4.6Z'
  };
  function control(text, icon, className, handler) {
    const button = element('button', className);
    button.type = 'button';
    const art = svg('svg', { viewBox: '0 0 16 16', fill: 'none', stroke: 'currentColor', 'stroke-width': 1.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': true });
    art.append(svg('path', { d: icons[icon] }));
    button.append(art, document.createTextNode(text));
    button.addEventListener('click', e => { e.stopPropagation(); handler(); });
    return button;
  }

  // Older conversations recorded one resultId; newer responses name each direction.
  function directionsFor(turn) {
    const directions = [...(turn.variants || [])];
    const known = new Set(directions.map(v => v.resultId).filter(Boolean));
    const ids = turn.resultIds?.length ? turn.resultIds : [turn.resultId];
    for (const id of ids) {
      if (id && !known.has(id)) {
        directions.push({ status: 'done', resultId: id });
        known.add(id);
      }
    }
    return directions;
  }

  const progressLabels = { queued: '等待出图', running: '正在出图', done: '等待载入结果', error: '未完成' };

  // Siblings in a single turn stay in the requested order as individual images finish.
  function layout(state) {
    const roots = [];
    const items = new Map(state.nodes.map(node => [node.id, { id: node.id, parent: node.parentId, node, children: [] }]));
    for (const task of state.tasks) {
      if (task.status !== 'pending') continue;
      const id = 'pending:' + task.id;
      items.set(id, { id, parent: task.baseId, task, children: [] });
    }
    for (const turn of state.turns || []) {
      const directions = directionsFor(turn);
      if (!directions.length && turn.status === 'running' && turn.mode === 'image') {
        directions.push({ status: 'running' });
      }
      const group = [];
      directions.forEach((direction, index) => {
        const title = direction.title || (directions.length > 1 ? '方向 ' + (index + 1) : '');
        let item = items.get(direction.resultId);
        if (item?.group) return;
        if (!item) {
          const id = 'pending:' + turn.id + (directions.length > 1 ? ':' + index : '');
          const task = { id: turn.id, agent: turn.agent, instruction: title || turn.text,
            progress: direction.status, error: direction.error, fromChat: true };
          item = { id, parent: turn.baseId, task, children: [] };
          items.set(id, item);
        }
        item.group = group;
        item.title = title;
        group.push(item);
      });
    }
    const placed = new Set();
    for (const first of items.values()) {
      const group = first.group || [first];
      if (placed.has(group)) continue;
      placed.add(group);
      for (const item of group) {
        const parent = items.get(item.parent);
        if (parent) parent.children.push(item);
        else roots.push(item);
      }
    }
    function measure(item) {
      const childrenWidth = item.children.reduce((total, child, i) => total + (i ? CARD.gapX : 0) + measure(child), 0);
      item.span = Math.max(CARD.width, childrenWidth);
      return item.span;
    }
    let height = 0;
    const ordered = [];
    function place(item, left, y) {
      ordered.push(item);
      item.x = left + (item.span - CARD.width) / 2;
      item.y = y;
      item.height = item.node ? CARD.height : CARD.taskHeight;
      height = Math.max(height, y + item.height);
      let next = left;
      for (const child of item.children) {
        place(child, next, y + item.height + CARD.gapY);
        next += child.span + CARD.gapX;
      }
    }
    let cursor = 0;
    for (const root of roots) {
      measure(root);
      place(root, cursor, 0);
      cursor += root.span + CARD.gapX;
    }
    return { items, ordered, width: Math.max(CARD.width, cursor - CARD.gapX), height };
  }

  class StudioBoard {
    static directionsFor(turn) { return directionsFor(turn); }
    static progressLabel(status) { return progressLabels[status] || '等待出图'; }

    constructor(container, callbacks = {}) {
      this.container = container;
      this.callbacks = callbacks;
      this.scale = 1;
      this.tx = 0;
      this.ty = 0;
      this.rightInset = 0;
      this.ui = { mode: 'select' };
      this.signature = '';
      this.pointerMap = new Map();
      this.frames = new Map();
      this.cards = new Map();
      this.state = { nodes: [], tasks: [] };
      container.classList.add('studio-board');
      container.tabIndex = 0;
      if (!container.hasAttribute('aria-label')) container.setAttribute('aria-label', '方案与版本画布');
      this.world = element('div', 'sb-world');
      this.lines = svg('svg', { class: 'sb-connections', 'aria-hidden': true });
      this.world.append(this.lines);
      container.append(this.world);
      this.installInput();
      this.autoFit = true;
      this.observer = new ResizeObserver(() => {
        if (!this.plan) return;
        if (this.comparison) this.focusComparison(this.comparison, false);
        else if (this.autoFit) this.fit();
      });
      this.observer.observe(container);
    }

    setViewportInset(rightInset) {
      const next = Math.max(0, Number(rightInset) || 0);
      if (this.rightInset === next) return;
      this.rightInset = next;
      if (this.plan && this.autoFit) this.fit();
    }

    usableBounds() {
      const w = this.container.clientWidth;
      const h = this.container.clientHeight;
      const insetRight = w > this.rightInset + 240 ? this.rightInset : 0;
      return {
        left: 0,
        top: 68,
        width: Math.max(240, w - insetRight),
        height: Math.max(240, h - 148)
      };
    }

    setData(state, ui = {}) {
      const nextUI = { ...this.ui, ...ui };
      const signature = JSON.stringify([
        state.nodes.map(n => [n.id, n.label, n.url, n.source, n.variantTitle, n.parentId, n.reference, n.taskId, n.instruction]),
        state.tasks.map(t => [t.id, t.baseId, t.reference, t.instruction, t.agent, t.status, t.resultId]),
        (state.turns || []).map(t => [t.id, t.baseId, t.agent, t.mode, t.status, t.resultId, t.resultIds, t.variants, t.status === 'running' ? t.text : null]),
        state.finalId, nextUI.baseId, nextUI.reference, nextUI.taskId
      ]);
      if (nextUI.baseId !== this.ui.baseId) this.comparison = null;
      this.ui = nextUI;
      this.state = state;
      this.container.dataset.mode = this.ui.mode;
      if (signature === this.signature) return;
      this.signature = signature;
      this.render();
    }

    render() {
      this.plan = layout(this.state);
      this.frames.clear();
      this.cards.clear();
      this.world.replaceChildren(this.lines);
      this.lines.replaceChildren();
      this.world.style.width = this.plan.width + 'px';
      this.world.style.height = this.plan.height + 'px';
      this.lines.setAttribute('width', this.plan.width);
      this.lines.setAttribute('height', this.plan.height);
      const selectedTask = this.state.tasks.find(task => task.id === this.ui.taskId);
      const selectedNode = this.state.nodes.find(node => node.id === this.ui.baseId);
      const selectedReference = selectedTask ? selectedTask.reference :
        (this.ui.reference || selectedNode?.reference);
      for (const item of this.plan.ordered) {
        const parent = this.plan.items.get(item.parent);
        if (parent) this.versionLine(parent, item);
        const card = item.node ? this.makeNode(item.node, item.title) : this.makeTask(item.task);
        this.cards.set(item.id, card);
        card.style.left = item.x + 'px';
        card.style.top = item.y + 'px';
        this.world.append(card);
      }
      const referenceTarget = selectedTask ?
        (selectedTask.resultId || 'pending:' + selectedTask.id) : this.ui.baseId;
      if (selectedReference) {
        this.markOverlay(selectedReference);
        const from = this.plan.items.get(selectedReference.nodeId);
        const to = this.plan.items.get(referenceTarget);
        if (from && to && from !== to) this.referenceLine(from, to);
      }
      if (this.comparison) this.focusComparison(this.comparison, false);
      else if (this.autoFit) this.fit();
    }

    versionLine(parent, child) {
      const x1 = parent.x + CARD.width / 2, x2 = child.x + CARD.width / 2;
      const y1 = parent.y + parent.height, y2 = child.y, mid = (y1 + y2) / 2;
      const isHighlighted = child.id === this.ui.baseId || parent.id === this.ui.baseId;
      this.lines.append(svg('path', {
        d: 'M ' + x1 + ' ' + y1 + ' C ' + x1 + ' ' + mid + ', ' + x2 + ' ' + mid + ', ' + x2 + ' ' + y2,
        fill: 'none',
        stroke: isHighlighted ? 'rgba(125, 211, 252, 0.85)' : 'rgba(125, 211, 252, 0.34)',
        'stroke-width': isHighlighted ? 2 : 1.5
      }));
      this.lines.append(svg('circle', {
        cx: x2,
        cy: y2 - 4,
        r: isHighlighted ? 3.2 : 2.5,
        fill: isHighlighted ? '#bae6fd' : 'rgba(125, 211, 252, 0.55)'
      }));
    }

    referenceLine(from, to) {
      const right = to.x > from.x || to.x === from.x;
      const x1 = from.x + (right ? CARD.width : 0), x2 = to.x + (right ? 0 : CARD.width);
      const y1 = from.y + from.height * .47, y2 = to.y + to.height * .47;
      let path;
      if (to.x === from.x) {
        const outer = x1 + 26;
        path = 'M ' + x1 + ' ' + y1 + ' C ' + outer + ' ' + y1 + ', ' + outer + ' ' + y1 + ', ' + outer + ' ' + (y1 + 26) + ' V ' + (y2 - 26) + ' Q ' + outer + ' ' + y2 + ' ' + x1 + ' ' + y2;
      } else {
        const mid = (x1 + x2) / 2;
        path = 'M ' + x1 + ' ' + y1 + ' C ' + mid + ' ' + y1 + ', ' + mid + ' ' + y2 + ', ' + x2 + ' ' + y2;
      }
      this.lines.append(svg('path', {
        d: path,
        fill: 'none',
        stroke: '#7dd3fc',
        'stroke-width': 1.9,
        'stroke-dasharray': '5 5'
      }));
    }

    makeNode(node, directionTitle) {
      const base = node.id === this.ui.baseId;
      const card = element('article', 'sb-node' + (base ? ' is-base' : ''));
      card.dataset.nodeId = node.id;
      const roots = { A: '安坐狐狸', B: '眯眼狐狸' };
      const direction = node.variantTitle || directionTitle;
      const name = direction || (!node.parentId && node.source === '原稿' && roots[node.id]) || node.source || (node.parentId ? '迭代方案' : '设计方案');
      card.setAttribute('aria-label', '版本 ' + node.label + '，' + name);

      // Ice-blue selection badge & corner handles (displayed when selected as active base)
      card.append(
        element('span', 'sb-active-tag', node.label + ' · ' + name),
        element('i', 'sb-handle tl'),
        element('i', 'sb-handle tr'),
        element('i', 'sb-handle bl'),
        element('i', 'sb-handle br')
      );

      const head = element('div', 'sb-head');
      const flags = element('div', 'sb-head-end');
      if (base) flags.append(element('span', 'sb-flag is-base', '当前底稿'));
      if (node.id === this.state.finalId) flags.append(element('span', 'sb-flag is-final', '定稿'));
      const heading = element('div', 'sb-node-heading');
      const title = element('span', 'sb-title', name);
      title.title = name;
      heading.append(title);
      if (direction && node.source) heading.append(element('small', 'sb-source', node.source));
      head.append(element('span', 'sb-version', node.label), heading, flags);

      const media = element('div', 'sb-media');
      const frame = element('div', 'sb-frame');
      frame.dataset.imageId = node.id;
      frame.tabIndex = 0;
      frame.setAttribute('role', 'button');
      frame.setAttribute('aria-label', '版本 ' + node.label + '，回车选为底稿。圈选工具中方向键移动，Shift 加方向键调整大小，回车确认。');
      const img = element('img');
      img.alt = name + '，版本 ' + node.label;
      img.draggable = false;
      img.addEventListener('load', () => {
        if (!img.naturalWidth || !media.clientWidth) return;
        const ratio = Math.min(media.clientWidth / img.naturalWidth, media.clientHeight / img.naturalHeight);
        frame.style.width = (img.naturalWidth * ratio) + 'px';
        frame.style.height = (img.naturalHeight * ratio) + 'px';
      });
      img.addEventListener('error', () => {
        frame.setAttribute('data-failed', '');
        frame.append(element('span', 'sb-error', '图片暂时无法读取'));
      });
      img.src = node.url;
      frame.append(img);
      media.append(frame);
      this.frames.set(node.id, frame);

      const actions = element('div', 'sb-actions');
      const baseBtn = control(base ? '当前底稿' : '设为底稿', base ? 'check' : 'base', 'sb-control' + (base ? ' is-current' : ''), () => this.callbacks.onBase?.(node.id));
      baseBtn.setAttribute('aria-pressed', String(base));
      const markBtn = control('圈选', 'mark', 'sb-control', () => {
        this.callbacks.onMode?.('mark');
        this.frames.get(node.id)?.focus({ preventScroll: true });
      });
      const agentBtn = control('Agent', 'sparkle', 'sb-control is-agent', () => {
        this.callbacks.onAgent?.(node.id);
      });
      agentBtn.title = '以此图为底稿唤出 Agent';
      actions.append(baseBtn, markBtn, agentBtn);
      card.append(head, media, actions);
      return card;
    }

    makeTask(task) {
      const card = element('div', 'sb-task' + (task.id === this.ui.taskId ? ' is-active' : ''));
      card.dataset.taskId = task.id;
      const head = element('div', 'sb-task-heading');
      if (task.progress === 'error') card.classList.add('is-error');
      head.append(element('strong', '', task.fromChat ? StudioBoard.progressLabel(task.progress) : '等待新图'), element('span', 'sb-task-agent', task.agent));
      const detail = element('div', 'sb-task-detail', task.instruction);
      detail.title = task.error || task.instruction;
      card.append(head, detail, control(task.fromChat ? '查看对话' : '查看任务', 'arrow', 'sb-task-button', () => this.callbacks.onTask?.(task.id)));
      return card;
    }

    markOverlay(ref, temporary = false) {
      const frame = this.frames.get(ref.nodeId);
      if (!frame) return;
      const selector = temporary ? '.sb-selection.is-draft' : '.sb-selection:not(.is-draft)';
      const overlay = frame.querySelector(selector) || element('div', 'sb-selection' + (temporary ? ' is-draft' : ''));
      Object.assign(overlay.style, { left: (100 * ref.x) + '%', top: (100 * ref.y) + '%', width: (100 * ref.w) + '%', height: (100 * ref.h) + '%' });
      frame.append(overlay);
    }

    localPoint(clientX, clientY) {
      const b = this.container.getBoundingClientRect();
      return { x: clientX - b.left, y: clientY - b.top };
    }

    changeZoom(value, point) {
      const previous = this.scale;
      this.scale = clamp(value, .12, 2.5);
      this.tx = point.x - (point.x - this.tx) * (this.scale / previous);
      this.ty = point.y - (point.y - this.ty) * (this.scale / previous);
      this.transform();
    }

    transform() {
      this.world.style.transform = 'translate(' + this.tx + 'px,' + this.ty + 'px) scale(' + this.scale + ')';
      this.callbacks.onTransform?.(this.tx, this.ty, this.scale);
      const pct = Math.round(this.scale * 100);
      if (this.lastZoom !== pct) {
        this.lastZoom = pct;
        this.callbacks.onZoom?.(this.scale);
      }
    }

    setZoom(value) {
      if (!Number.isFinite(value) || value <= 0) return;
      this.autoFit = false;
      this.comparison = null;
      const area = this.usableBounds();
      this.changeZoom(value, { x: area.left + area.width / 2, y: area.top + area.height / 2 });
    }
    zoomBy(multiplier) { this.setZoom(this.scale * multiplier); }

    fit() {
      this.comparison = null;
      const area = this.usableBounds();
      if (!this.plan || !area.width || !area.height) return;
      const padX = area.width < 550 ? 22 : 52;
      const padY = area.height < 400 ? 28 : 54;
      this.scale = clamp(Math.min((area.width - padX * 2) / this.plan.width, (area.height - padY * 2) / Math.max(CARD.height, this.plan.height)), .12, 1.08);
      this.tx = area.left + (area.width - this.plan.width * this.scale) / 2;
      this.ty = area.top + (area.height - this.plan.height * this.scale) / 2;
      this.transform();
    }

    focus(id) {
      this.comparison = null;
      this.focusGroup([id]);
    }

    focusComparison(turnId, highlight = true) {
      const turn = this.state.turns?.find(item => item.id === turnId);
      if (!turn) return;
      this.comparison = turnId;
      const ids = directionsFor(turn).map((direction, i) => (
        this.plan?.items.has(direction.resultId) ? direction.resultId : 'pending:' + turn.id + ':' + i
      ));
      this.focusGroup(ids, highlight);
    }

    focusGroup(ids, highlight = true) {
      if (!this.plan) return;
      const items = ids.map(id => this.plan.items.get(id) || this.plan.items.get('pending:' + id)).filter(Boolean);
      if (!items.length) return;
      const left = Math.min(...items.map(item => item.x)), top = Math.min(...items.map(item => item.y));
      const right = Math.max(...items.map(item => item.x + CARD.width)), bottom = Math.max(...items.map(item => item.y + item.height));
      this.autoFit = false;
      const area = this.usableBounds();
      this.scale = Math.max(.08, Math.min(Math.max(.90, this.scale), (area.width - 44) / (right - left), (area.height - 52) / (bottom - top)));
      this.tx = area.left + area.width / 2 - (left + right) / 2 * this.scale;
      this.ty = area.top + area.height / 2 - (top + bottom) / 2 * this.scale;
      this.transform();
      if (!highlight) return;
      for (const item of items) {
        const card = this.cards.get(item.id);
        if (card) {
          card.classList.remove('is-focus');
          void card.offsetWidth;
          card.classList.add('is-focus');
        }
      }
    }

    installInput() {
      const board = this.container;
      board.addEventListener('pointerdown', e => this.pointerStart(e));
      board.addEventListener('pointermove', e => this.pointerMove(e));
      board.addEventListener('pointerup', e => this.pointerEnd(e, false));
      board.addEventListener('pointercancel', e => this.pointerEnd(e, true));
      board.addEventListener('wheel', e => {
        e.preventDefault();
        this.autoFit = false;
        this.comparison = null;
        const unit = e.deltaMode === 1 ? 16 : (e.deltaMode === 2 ? board.clientHeight : 1);
        if (e.ctrlKey || e.metaKey) this.changeZoom(this.scale * Math.exp(-e.deltaY * unit * .01), this.localPoint(e.clientX, e.clientY));
        else {
          this.tx -= (e.shiftKey && !e.deltaX ? e.deltaY : e.deltaX) * unit;
          this.ty -= (e.shiftKey && !e.deltaX ? 0 : e.deltaY) * unit;
          this.transform();
        }
      }, { passive: false });
      board.addEventListener('keydown', e => {
        const frame = e.target.closest?.('.sb-frame');
        if (frame && this.ui.mode === 'mark' && ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Enter', 'Escape'].includes(e.key)) {
          if (frame.hasAttribute('data-failed')) return;
          e.preventDefault(); e.stopPropagation();
          this.keyMark(frame, e);
        } else if (frame && e.key === 'Enter') {
          e.preventDefault();
          this.callbacks.onBase?.(frame.dataset.imageId);
        } else if (e.code === 'Space' && !e.target.closest('button')) {
          e.preventDefault(); board.dataset.space = 'true';
        }
      });
      window.addEventListener('keyup', e => { if (e.code === 'Space') delete board.dataset.space; });
      window.addEventListener('blur', () => { delete board.dataset.space; this.resetGesture(); this.pointerMap.clear(); });
    }

    discardDraft() {
      this.world.querySelectorAll('.sb-selection.is-draft').forEach(el => el.remove());
      this.keyboardRef = null;
    }

    keyMark(frame, e) {
      const nodeId = frame.dataset.imageId;
      let r = this.keyboardRef;
      if (!r || r.nodeId !== nodeId) {
        this.discardDraft();
        r = { nodeId, x: .35, y: .35, w: .3, h: .3 };
      }
      if (e.key === 'Escape') { this.discardDraft(); this.callbacks.onMode?.('select'); return; }
      if (e.key === 'Enter') { this.discardDraft(); this.callbacks.onReference?.(r); this.callbacks.onMode?.('select'); return; }
      const dx = e.key === 'ArrowRight' ? .025 : e.key === 'ArrowLeft' ? -.025 : 0;
      const dy = e.key === 'ArrowDown' ? .025 : e.key === 'ArrowUp' ? -.025 : 0;
      if (e.shiftKey) { r.w = clamp(r.w + dx, .025, 1 - r.x); r.h = clamp(r.h + dy, .025, 1 - r.y); }
      else { r.x = clamp(r.x + dx, 0, 1 - r.w); r.y = clamp(r.y + dy, 0, 1 - r.h); }
      this.keyboardRef = r;
      this.markOverlay(r, true);
    }

    resetGesture() {
      this.gesture = null;
      delete this.container.dataset.drag;
      this.discardDraft();
    }

    pointerStart(e) {
      if ((e.button !== 0 && e.button !== 1) || e.target.closest('button') || !this.world) return;
      this.pointerMap.set(e.pointerId, { x: e.clientX, y: e.clientY });
      this.container.setPointerCapture(e.pointerId);
      if (this.pointerMap.size === 2) {
        this.comparison = null;
        this.resetGesture();
        const [p, q] = [...this.pointerMap.values()];
        this.gesture = { type: 'pinch', span: Math.hypot(q.x - p.x, q.y - p.y), center: this.localPoint((p.x + q.x) / 2, (p.y + q.y) / 2) };
        this.autoFit = false;
        return;
      }
      const frame = e.target.closest('.sb-frame');
      const card = e.target.closest('.sb-node,.sb-task');
      const pan = e.button === 1 || this.ui.mode === 'pan' || this.container.dataset.space === 'true' || !card;
      const start = { x: e.clientX, y: e.clientY };
      e.preventDefault();
      this.container.focus({ preventScroll: true });
      if (pan) {
        this.gesture = { type: 'pan', start, tx: this.tx, ty: this.ty };
        this.container.dataset.drag = 'pan';
      } else if (this.ui.mode === 'mark' && frame && !frame.hasAttribute('data-failed')) {
        this.discardDraft();
        const bounds = frame.getBoundingClientRect();
        this.gesture = { type: 'mark', start, bounds, id: frame.dataset.imageId };
      } else if (this.ui.mode === 'select') this.gesture = { type: 'select', start, card };
    }

    region(g, x, y) {
      const b = g.bounds;
      const fx = value => clamp((value - b.left) / b.width, 0, 1);
      const fy = value => clamp((value - b.top) / b.height, 0, 1);
      const x1 = fx(g.start.x), y1 = fy(g.start.y), x2 = fx(x), y2 = fy(y);
      return { nodeId: g.id, x: Math.min(x1, x2), y: Math.min(y1, y2), w: Math.abs(x2 - x1), h: Math.abs(y2 - y1) };
    }

    pointerMove(e) {
      if (!this.pointerMap.has(e.pointerId)) return;
      this.pointerMap.set(e.pointerId, { x: e.clientX, y: e.clientY });
      const g = this.gesture;
      if (!g) return;
      if (g.type === 'pinch' && this.pointerMap.size === 2) {
        const [p, q] = [...this.pointerMap.values()];
        const span = Math.hypot(q.x - p.x, q.y - p.y);
        const center = this.localPoint((p.x + q.x) / 2, (p.y + q.y) / 2);
        this.tx += center.x - g.center.x; this.ty += center.y - g.center.y;
        this.changeZoom(this.scale * span / Math.max(1, g.span), center);
        g.span = span; g.center = center;
      } else if (g.type === 'pan') {
        this.autoFit = false;
        this.comparison = null;
        this.tx = g.tx + e.clientX - g.start.x;
        this.ty = g.ty + e.clientY - g.start.y;
        this.transform();
      } else if (g.type === 'mark') this.markOverlay(this.region(g, e.clientX, e.clientY), true);
    }

    pointerEnd(e, cancelled) {
      if (!this.pointerMap.delete(e.pointerId)) return;
      const g = this.gesture;
      this.resetGesture();
      if (!g || cancelled) return;
      if (g.type === 'mark') {
        const ref = this.region(g, e.clientX, e.clientY);
        if (ref.w * g.bounds.width < 4 || ref.h * g.bounds.height < 4) return;
        this.callbacks.onReference?.(ref);
        this.callbacks.onMode?.('select');
      } else if (g.type === 'select' && Math.hypot(e.clientX - g.start.x, e.clientY - g.start.y) < 6) {
        if (g.card.dataset.nodeId) this.callbacks.onBase?.(g.card.dataset.nodeId);
        else if (g.card.dataset.taskId) this.callbacks.onTask?.(g.card.dataset.taskId);
      }
    }
  }

  window.StudioBoard = StudioBoard;
})();
