(() => {
  'use strict';

  const CARD = { width: 286, height: 366, taskHeight: 104, promptGap: 14, promptHeight: 150, gapX: 54, gapY: 76 };
  const MODEL = { width: 320, height: 360 };
  const modelKey = id => 'model:' + id;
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
    trash: 'M2.5 4.5h11M6 4.5v-2h4v2M4 4.5l.7 9h6.6l.7-9M6.7 7v4M9.3 7v4',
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

  function referencesFor(record) {
    if (Array.isArray(record?.references)) return record.references;
    if (!record?.reference) return [];
    const ref = { ...record.reference };
    if (record.placement) ref.placement = record.placement;
    return [ref];
  }

  // Use the image's short edge as one unit, just like the raster delivered to the Agent.
  function sketchOverlay(image, strokes) {
    const unit = Math.min(image.naturalWidth, image.naturalHeight);
    const w = unit ? image.naturalWidth / unit : 1;
    const h = unit ? image.naturalHeight / unit : 1;
    const layer = svg('svg', { class: 'sb-sketch', viewBox: '0 0 ' + w + ' ' + h,
      'aria-hidden': true, fill: 'none', 'stroke-linecap': 'round', 'stroke-linejoin': 'round' });
    for (const { points } of strokes) {
      const path = points.map(([x, y], i) => (i ? 'L' : 'M') + x * w + ' ' + y * h).join(' ')
        + (points.length === 1 ? ' l0 0' : '');
      layer.append(svg('path', { d: path, stroke: 'white', 'stroke-width': .014 }),
        svg('path', { d: path, class: 'sb-stroke', stroke: '#e32660', 'stroke-width': .008 }));
    }
    return layer;
  }

  const progressLabels = { queued: '等待出图', running: '正在出图', done: '等待载入结果', error: '未完成' };
  const promptLabels = { 'tool-call': '工具调用提示词', 'agent-reported': 'Agent 回报的提示词', 'task-delivery': '交付的提示词' };

  // Siblings in a single turn stay in the requested order as individual images finish.
  function layout(state) {
    const items = new Map(state.nodes.map(node => [node.id, { id: node.id, parent: node.parentId, node }]));
    const deleted = state.deletedNodes || {};
    const visibleBase = id => deleted[id] ? deleted[id].parentId : id;
    for (const task of state.tasks) {
      if (task.status !== 'pending') continue;
      const id = 'pending:' + task.id;
      items.set(id, { id, parent: visibleBase(task.baseId), task });
    }
    const turnGroups = [];
    for (const turn of state.turns || []) {
      const directions = directionsFor(turn);
      if (!directions.length && turn.status === 'running' && (turn.mode === 'image' || turn.imageBrief)) {
        directions.push({ status: 'running' });
      }
      const group = [];
      directions.forEach((direction, index) => {
        if (deleted[direction.resultId]) return;
        const title = direction.title || (directions.length > 1 ? '方向 ' + (index + 1) : '');
        let item = items.get(direction.resultId);
        if (item?.group) return;
        if (!item) {
          const id = 'pending:' + turn.id + (directions.length > 1 ? ':' + index : '');
          const task = { id: turn.id, agent: turn.activeAgent || turn.imageAgent || turn.agent, instruction: title || turn.text,
            progress: direction.status, error: direction.error, fromChat: true };
          item = { id, parent: visibleBase(turn.baseId), task };
          items.set(id, item);
        }
        item.group = group;
        item.turnId = turn.id;
        item.title = title;
        group.push(item);
      });
      if (group.length) turnGroups.push(group);
    }
    // Nodes arrive in completion order. Fill each turn's place in the list in
    // request order, leaving uploads and legacy items in their original order.
    const ordered = [];
    const seenGroups = new Set();
    for (const item of items.values()) {
      if (!item.group) ordered.push(item);
      else if (!seenGroups.has(item.group)) {
        ordered.push(...turnGroups[seenGroups.size]);
        seenGroups.add(item.group);
      }
    }
    const step = CARD.width + CARD.gapX;
    const nextOffset = new Map();

    // Manual positions take precedence. Keep occupied rectangles sorted so a
    // single pass can find the first free slot to the right of a base.
    const occupied = [];
    function reserve(item) {
      const index = occupied.findIndex(other => other.x > item.x);
      if (index === -1) occupied.push(item);
      else occupied.splice(index, 0, item);
    }
    // A model is independent of the image version tree. Honor explicit drops
    // immediately, then fill free space around the finished image layout.
    const models = (state.models || []).map(model => {
      const item = { id: modelKey(model.id), model, ...MODEL, reservedHeight: MODEL.height };
      items.set(item.id, item);
      if (model.boardPosition) {
        item.x = model.boardPosition.x;
        item.y = model.boardPosition.y;
        reserve(item);
      }
      return item;
    });
    for (const item of ordered) {
      const parent = items.get(item.parent);
      item.offsetX = nextOffset.get(parent) || 0;
      nextOffset.set(parent, item.offsetX + step);
      item.width = CARD.width;
      item.height = item.node ? CARD.height : CARD.taskHeight;
      if (item.node?.generationPrompt) item.height += CARD.promptGap + CARD.promptHeight;
      // Pending cards need room for both the result and its prompt on arrival.
      item.reservedHeight = item.node ? item.height : CARD.height + CARD.promptGap + CARD.promptHeight;
      if (item.node?.boardPosition) {
        item.x = item.node.boardPosition.x;
        item.y = item.node.boardPosition.y;
        reserve(item);
      }
    }
    function freeX(x, y, height, row, width = CARD.width) {
      const span = row ? step * row.length : width + CARD.gapX;
      for (const other of occupied) {
        if (other.x >= x + span) break;
        if (row && other.group === row) continue;
        const after = other.x + other.width + CARD.gapX;
        if (after <= x || other.y + other.reservedHeight + CARD.gapY <= y ||
            y + height + CARD.gapY <= other.y) continue;
        x = after;
      }
      return x;
    }
    function place(item) {
      if (item.x != null) return;
      const parent = items.get(item.parent);
      if (parent) place(parent);
      // Reconstruct the original row including the slots of dragged siblings.
      // Only relocate a card if a manual position actually covers its slot.
      const row = parent && item.group?.every(s => s.parent === item.parent) ? item.group : [item];
      const y = parent ? parent.y + parent.height + CARD.gapY : 0;
      const height = Math.max(...row.map(s => s.reservedHeight));
      const start = freeX((parent?.x ?? 0) + row[0].offsetX, y, height, row);
      const manual = row.filter(s => s.node?.boardPosition);
      const displaced = [];
      for (const [index, sibling] of row.entries()) {
        if (sibling.node?.boardPosition) continue;
        sibling.x = start + index * step;
        sibling.y = y;
        if (manual.some(other => Math.abs(other.x - sibling.x) < CARD.width &&
            other.y < y + sibling.reservedHeight && y < other.y + other.reservedHeight)) {
          displaced.push(sibling);
        } else reserve(sibling);
      }
      for (const sibling of displaced) {
        sibling.x = freeX(sibling.x, y, sibling.reservedHeight);
        reserve(sibling);
      }
    }
    for (const item of ordered) place(item);
    for (const item of models) {
      if (item.x == null) {
        const parent = items.get(modelKey(item.model.parentModelId));
        const source = parent?.x != null ? parent : items.get(item.model.sourceNodeId);
        item.y = source?.y ?? 0;
        item.x = freeX(source ? source.x + source.width + CARD.gapX : 0, item.y, item.height, null, item.width);
        reserve(item);
      }
      ordered.push(item);
    }
    return { items, ordered };
  }

  function boundsFor(items) {
    if (!items.length) return { left: 0, top: 0, width: CARD.width, height: CARD.height };
    const left = Math.min(...items.map(item => item.x)), top = Math.min(...items.map(item => item.y));
    const right = Math.max(...items.map(item => item.x + item.width)), bottom = Math.max(...items.map(item => item.y + item.height));
    return { left, top, width: right - left, height: bottom - top };
  }

  class StudioBoard {
    static layout(state) { return layout(state); }
    static directionsFor(turn) { return directionsFor(turn); }
    static referencesFor(record) { return referencesFor(record); }
    static sketchOverlay(image, strokes) { return sketchOverlay(image, strokes); }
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
      this.prompts = new Map();
      this.state = { nodes: [], tasks: [] };
      container.classList.add('studio-board');
      container.tabIndex = 0;
      if (!container.hasAttribute('aria-label')) container.setAttribute('aria-label', '方案与版本画布');
      this.world = element('div', 'sb-world');
      this.lines = svg('svg', { class: 'sb-connections', width: 1, height: 1, 'aria-hidden': true });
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
        state.projectId,
        state.deletedNodes,
        state.models,
        state.nodes.map(n => [n.id, n.label, n.url, n.source, n.variantTitle, n.parentId, n.boardPosition, referencesFor(n), n.sketch, n.taskId, n.instruction, n.generationPrompt, n.generationPromptSource]),
        state.tasks.map(t => [t.id, t.baseId, referencesFor(t), t.sketch, t.instruction, t.agent, t.status, t.resultId]),
        (state.turns || []).map(t => [t.id, t.baseId, t.agent, t.imageAgent, t.activeAgent, t.mode, t.status, t.resultId, t.resultIds, t.variants, t.status === 'running' ? t.text : null]),
        state.finalId, nextUI.baseId, nextUI.references, nextUI.sketch, nextUI.taskId, nextUI.mode
      ]);
      if (nextUI.mode !== this.ui.mode || nextUI.baseId !== this.ui.baseId || state.projectId !== this.state.projectId) this.resetGesture();
      if (nextUI.baseId !== this.ui.baseId) this.comparison = null;
      this.ui = nextUI;
      this.state = state;
      this.container.dataset.mode = this.ui.mode;
      if (signature === this.signature) return;
      this.signature = signature;
      this.render();
    }

    render() {
      this.plan = StudioBoard.layout(this.state);
      // A new result may arrive while another image is still under the pointer.
      if (this.gesture?.modelId && !this.plan.items.has(this.gesture.nodeId)) this.resetGesture(false);
      const dragged = this.gesture?.type === 'move' && this.plan.items.get(this.gesture.nodeId);
      if (dragged) Object.assign(dragged, this.gesture.position);
      this.frames.clear();
      // Preserve the model viewer, camera and in-progress annotations during
      // background updates. Release its resources when it leaves the project.
      const sameProject = this.cardProject === this.state.projectId;
      for (const [id, card] of this.cards) {
        if (card.dataset.modelId) {
          if (sameProject && this.plan.items.get(id)?.model) continue;
          this.callbacks.removeModel?.(card);
        }
        card.remove();
        this.cards.delete(id);
      }
      // Keep prompt fields mounted while other versions refresh, including their native text selection.
      for (const [id, prompt] of this.prompts) {
        if (this.plan.items.get(id)?.node?.generationPrompt && sameProject) continue;
        prompt.remove();
        this.prompts.delete(id);
      }
      this.cardProject = this.state.projectId;
      const selectedTask = this.state.tasks.find(task => task.id === this.ui.taskId);
      const selectedNode = this.state.nodes.find(node => node.id === this.ui.baseId);
      const draftRefs = referencesFor(this.ui);
      const composing = draftRefs.length || this.ui.sketch || ['mark', 'sketch'].includes(this.ui.mode);
      const historical = selectedTask || (!composing && selectedNode);
      const selectedRefs = historical ? referencesFor(historical) : draftRefs;
      for (const item of this.plan.ordered) {
        if (item.model) {
          const previous = this.cards.get(item.id);
          const card = this.callbacks.makeModel(item.model, previous);
          if (card !== previous) {
            if (previous) {
              this.callbacks.removeModel?.(previous);
              previous.remove();
            }
            card.classList.add('sb-model');
            card.dataset.modelId = item.model.id;
            this.cards.set(item.id, card);
            this.world.append(card);
          }
          this.positionCard(item);
          continue;
        }
        const card = item.node ? this.makeNode(item.node, item.title) : this.makeTask(item.task);
        this.cards.set(item.id, card);
        const prompt = item.node?.generationPrompt ? this.renderPrompt(item) : null;
        this.world.insertBefore(card, prompt);
        this.positionCard(item);
      }
      const referenceTarget = selectedTask ?
        (selectedTask.resultId || 'pending:' + selectedTask.id) : this.ui.baseId;
      selectedRefs.forEach((ref, i) => this.markOverlay(ref, false, (historical ? '来源 ' : '#') + (i + 1)));
      const sketch = historical ? historical.sketch : this.ui.sketch;
      if (sketch) this.showSketch(sketch);
      this.referenceEdges = [];
      const to = this.plan.items.get(referenceTarget);
      for (const source of new Set(selectedRefs.map(ref => ref.nodeId))) {
        const from = this.plan.items.get(source);
        if (from && to && from !== to) this.referenceEdges.push([from, to]);
      }
      this.drawConnections();
      if (this.comparison) this.focusComparison(this.comparison, false);
      else if (this.autoFit) this.fit();
    }

    positionCard(item) {
      const card = this.cards.get(item.id);
      card.style.left = item.x + 'px';
      card.style.top = item.y + 'px';
      const moving = this.gesture?.type === 'move' && this.gesture.nodeId === item.id;
      card.classList.toggle('is-moving', moving);
      const prompt = this.prompts.get(item.id);
      if (prompt) {
        prompt.classList.toggle('is-moving', moving);
        prompt.style.left = card.style.left;
        prompt.style.top = (item.y + CARD.height + CARD.promptGap) + 'px';
      }
    }

    drawConnections() {
      this.lines.replaceChildren();
      for (const child of this.plan.ordered) {
        if (child.model) {
          const source = this.plan.items.get(child.model.sourceNodeId);
          const parent = this.plan.items.get(modelKey(child.model.parentModelId));
          if (parent?.model) this.modelLine(parent, child);
          if (source?.node && (!parent || parent.model.sourceNodeId !== source.id)) this.modelLine(source, child);
          continue;
        }
        const parent = this.plan.items.get(child.parent);
        if (parent) this.versionLine(parent, child);
      }
      for (const [from, to] of this.referenceEdges) this.referenceLine(from, to);
    }

    versionLine(parent, child) {
      const x1 = parent.x + CARD.width / 2, x2 = child.x + CARD.width / 2;
      const y1 = parent.y + parent.height, y2 = child.y, mid = (y1 + y2) / 2;
      let path = 'M ' + x1 + ' ' + y1 + ' C ' + x1 + ' ' + mid + ', ' + x2 + ' ' + mid + ', ' + x2 + ' ' + y2;
      if (parent.node?.generationPrompt) {
        // The version branches from the image. Route its edge beside the attached prompt.
        const side = x2 < x1 ? -1 : 1;
        const edgeX = x1 + side * CARD.width / 2, bendX = edgeX + side * 16;
        const edgeY = parent.y + CARD.height - 24;
        path = 'M ' + edgeX + ' ' + edgeY + ' Q ' + bendX + ' ' + edgeY + ', ' + bendX + ' ' + (edgeY + 16) +
          ' V ' + y1 + ' C ' + bendX + ' ' + mid + ', ' + x2 + ' ' + mid + ', ' + x2 + ' ' + y2;
      }
      const isHighlighted = child.id === this.ui.baseId || parent.id === this.ui.baseId;
      this.lines.append(svg('path', {
        d: path,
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
      const y1 = from.y + CARD.height * .47, y2 = to.y + (to.node ? CARD.height : CARD.taskHeight) * .47;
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

    modelLine(from, to) {
      const right = to.x + to.width / 2 >= from.x + from.width / 2;
      const sign = right ? 1 : -1;
      const x1 = from.x + (right ? from.width : 0), y1 = from.y + (from.model ? MODEL.height : CARD.height) / 2;
      let x2 = to.x + (right ? 0 : to.width);
      const y2 = to.y + to.height / 2;
      const gap = (x2 - x1) * sign;
      let d = `M ${x1} ${y1}`;
      if (gap < 0) {
        // Vertically stacked cards connect round the outside of the prompt.
        x2 += sign * to.width;
        const outer = (right ? Math.max(x1, x2) : Math.min(x1, x2)) + sign * 42;
        d += ` C ${outer} ${y1} ${outer} ${y2} ${x2} ${y2}`;
      } else if (gap >= CARD.width && Math.abs(y1 - y2) < MODEL.height / 2) {
        // A sibling may occupy the space between the source and the model.
        const top = Math.min(from.y, to.y) - 42;
        const a = x1 + sign * 22, b = x2 - sign * 22;
        d += ` Q ${a} ${y1} ${a} ${y1 - 22} V ${top + 16} Q ${a} ${top} ${a + sign * 16} ${top}` +
          ` H ${b - sign * 16} Q ${b} ${top} ${b} ${top + 16} V ${y2 - 22} Q ${b} ${y2} ${x2} ${y2}`;
      } else {
        const mid = (x1 + x2) / 2;
        d += ` C ${mid} ${y1} ${mid} ${y2} ${x2} ${y2}`;
      }
      const line = svg('g', { class: 'sb-model-line', 'data-model-id': to.model.id,
        color: from.model ? '#bca7ff' : 'var(--model-accent, #5eead4)', opacity: this.ui.baseId === from.id ? 1 : .7 });
      line.append(svg('path', { d, fill: 'none', stroke: 'currentColor', 'stroke-width': 1.8 }),
        svg('circle', { cx: x1, cy: y1, r: 3, fill: 'currentColor' }),
        svg('circle', { cx: x2, cy: y2, r: 3, fill: 'currentColor' }));
      this.lines.append(line);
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
      const remove = control('', 'trash', 'sb-control sb-delete', () => this.callbacks.onDelete?.(node.id));
      remove.title = '删除设计 ' + node.label;
      remove.setAttribute('aria-label', remove.title);
      flags.append(remove);
      const heading = element('div', 'sb-node-heading');
      const title = element('span', 'sb-title', name);
      title.title = name;
      heading.append(title);
      if (direction && node.source) heading.append(element('small', 'sb-source', node.source));
      if (!node.generationPrompt && node.generationPromptSource === 'unavailable') {
        heading.append(element('small', 'sb-source', '本次未取得提示词原文'));
      }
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

    renderPrompt(item) {
      const node = item.node;
      let panel = this.prompts.get(node.id);
      if (!panel) {
        panel = element('section', 'sb-prompt');
        panel.dataset.promptFor = node.id;
        const head = element('div', 'sb-prompt-head');
        const title = element('strong');
        const copy = element('button', 'sb-control', '复制全文');
        copy.type = 'button';
        copy.setAttribute('aria-live', 'polite');
        const field = element('textarea', 'sb-prompt-text');
        field.readOnly = true;
        field.spellcheck = false;
        let feedbackTimer;
        copy.addEventListener('click', async () => {
          try {
            await navigator.clipboard.writeText(this.plan.items.get(node.id).node.generationPrompt);
            copy.textContent = '已复制';
          } catch {
            field.focus({ preventScroll: true });
            field.select();
            copy.textContent = document.execCommand('copy') ? '已复制' : '已选中全文';
          }
          clearTimeout(feedbackTimer);
          feedbackTimer = setTimeout(() => { copy.textContent = '复制全文'; }, 1600);
        });
        head.append(title, copy);
        panel.append(head, field);
        this.world.append(panel);
        this.prompts.set(node.id, panel);
      }
      const label = node.label + ' · ' + (promptLabels[node.generationPromptSource] || '出图提示词');
      panel.setAttribute('aria-label', label);
      const field = panel.querySelector('textarea');
      field.setAttribute('aria-label', label + '原文');
      // textarea.value normalizes CRLF. Compare the original value to preserve the selection on refresh.
      if (field.defaultValue !== node.generationPrompt) field.defaultValue = node.generationPrompt;
      panel.querySelector('strong').textContent = label;
      panel.style.height = CARD.promptHeight + 'px';
      return panel;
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

    markOverlay(ref, temporary = false, label = '') {
      const frame = this.frames.get(ref.nodeId);
      if (!frame) return;
      const transient = temporary && frame.querySelector('.sb-selection.is-draft');
      const overlay = transient || element('div', 'sb-selection' + (temporary ? ' is-draft' : ''));
      if (label) overlay.append(element('span', 'sb-selection-number', label));
      Object.assign(overlay.style, { left: (100 * ref.x) + '%', top: (100 * ref.y) + '%', width: (100 * ref.w) + '%', height: (100 * ref.h) + '%' });
      frame.append(overlay);
    }

    showSketch(sketch) {
      const frame = this.frames.get(sketch.nodeId), img = frame?.querySelector('img');
      if (!img) return;
      const show = () => frame.append(sketchOverlay(img, sketch.strokes));
      if (img.naturalWidth) show();
      else img.addEventListener('load', show, { once: true });
    }

    sampleStroke(g, e, final = false) {
      const b = g.bounds;
      const x = +clamp((e.clientX - b.left) / b.width, 0, 1).toFixed(5);
      const y = +clamp((e.clientY - b.top) / b.height, 0, 1).toFixed(5);
      const last = g.points[g.points.length - 1];
      if (last && ((last[0] === x && last[1] === y) ||
          (!final && Math.hypot((x - last[0]) * b.width, (y - last[1]) * b.height) < 1))) return;
      g.points.push([x, y]);
    }

    previewStroke(g) {
      const frame = this.frames.get(g.id);
      if (!frame) return;
      if (!g.layer || g.layer.parentNode !== frame) {
        g.layer = sketchOverlay(frame.querySelector('img'), []);
        g.layer.classList.add('is-draft');
        g.layer.append(svg('polyline', { stroke: 'white', 'stroke-width': .014 }),
          svg('polyline', { class: 'sb-stroke', stroke: '#e32660', 'stroke-width': .008 }));
        frame.append(g.layer);
        g.rendered = 0;
      }
      const box = g.layer.viewBox.baseVal;
      while (g.rendered < g.points.length) {
        const [x, y] = g.points[g.rendered];
        for (const line of g.layer.children) {
          const p = g.layer.createSVGPoint();
          p.x = x * box.width; p.y = y * box.height;
          line.points.appendItem(p);
          if (!g.rendered) {
            const dot = g.layer.createSVGPoint();
            dot.x = p.x; dot.y = p.y;
            line.points.appendItem(dot);
          }
        }
        g.rendered++;
      }
    }

    localPoint(clientX, clientY) {
      const b = this.container.getBoundingClientRect();
      return { x: clientX - b.left, y: clientY - b.top };
    }

    modelDropPosition(clientX, clientY) {
      const point = this.localPoint(clientX, clientY);
      return {
        x: Math.round((point.x - this.tx) / this.scale - MODEL.width / 2),
        y: Math.round((point.y - this.ty) / this.scale - MODEL.height / 2)
      };
    }

    changeZoom(value, point) {
      const previous = this.scale;
      this.scale = clamp(value, Math.min(.12, previous), 2.5);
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
      const bounds = boundsFor(this.plan.ordered);
      this.scale = Math.min(1.08, (area.width - padX * 2) / bounds.width, (area.height - padY * 2) / Math.max(CARD.height, bounds.height));
      this.tx = area.left + area.width / 2 - (bounds.left + bounds.width / 2) * this.scale;
      this.ty = area.top + area.height / 2 - (bounds.top + bounds.height / 2) * this.scale;
      this.transform();
    }

    focus(id) {
      this.comparison = null;
      this.focusGroup([id]);
    }

    focusComparison(turnId, highlight = true) {
      if (!this.plan) return;
      const ids = this.plan.ordered.filter(item => item.turnId === turnId).map(item => item.id);
      if (!ids.length) return this.fit();
      this.comparison = turnId;
      this.focusGroup(ids, highlight);
    }

    focusGroup(ids, highlight = true) {
      if (!this.plan) return;
      const items = ids.map(id => this.plan.items.get(id) || this.plan.items.get('pending:' + id)).filter(Boolean);
      if (!items.length) return;
      const bounds = boundsFor(items);
      this.autoFit = false;
      const area = this.usableBounds();
      this.scale = Math.min(Math.max(.90, this.scale), (area.width - 44) / bounds.width, (area.height - 52) / bounds.height);
      this.tx = area.left + area.width / 2 - (bounds.left + bounds.width / 2) * this.scale;
      this.ty = area.top + area.height / 2 - (bounds.top + bounds.height / 2) * this.scale;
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
        if (e.target.closest('[data-model-interactive]')) return;
        if (!e.ctrlKey && !e.metaKey && e.target.closest('.sb-prompt-text')) return;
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
        if (e.target.closest('[data-model-interactive]')) { e.stopPropagation(); return; }
        if (e.target.closest('.sb-prompt')) return;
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
      this.world.querySelectorAll('.sb-selection.is-draft,.sb-sketch.is-draft').forEach(el => el.remove());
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
      if (e.key === 'Enter') {
        this.discardDraft();
        this.callbacks.onReference?.(r);
        this.frames.get(nodeId)?.focus({ preventScroll: true });
        return;
      }
      const dx = e.key === 'ArrowRight' ? .025 : e.key === 'ArrowLeft' ? -.025 : 0;
      const dy = e.key === 'ArrowDown' ? .025 : e.key === 'ArrowUp' ? -.025 : 0;
      if (e.shiftKey) { r.w = clamp(r.w + dx, .025, 1 - r.x); r.h = clamp(r.h + dy, .025, 1 - r.y); }
      else { r.x = clamp(r.x + dx, 0, 1 - r.w); r.y = clamp(r.y + dy, 0, 1 - r.h); }
      this.keyboardRef = r;
      this.markOverlay(r, true);
    }

    resetGesture(cancelMove = true) {
      const movedId = this.gesture?.type === 'move' && this.gesture.nodeId;
      this.gesture = null;
      delete this.container.dataset.drag;
      this.discardDraft();
      if (movedId) {
        if (cancelMove) this.render();
        else {
          this.cards.get(movedId)?.classList.remove('is-moving');
          this.prompts.get(movedId)?.classList.remove('is-moving');
        }
      }
    }

    pointerStart(e) {
      if ((e.button !== 0 && e.button !== 1) || e.target.closest('button,input,textarea,select,a,.sb-prompt,[data-model-interactive]') || !this.world) return;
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
      const card = e.target.closest('.sb-node,.sb-task,.sb-model');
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
      } else if (this.ui.mode === 'sketch' && frame && frame.dataset.imageId === this.ui.baseId && frame.querySelector('img').naturalWidth) {
        const g = this.gesture = { type: 'sketch', bounds: frame.getBoundingClientRect(), id: this.ui.baseId, points: [] };
        this.sampleStroke(g, e);
        this.previewStroke(g);
      } else if (this.ui.mode === 'select') {
        const { taskId, modelId } = card.dataset;
        const nodeId = modelId ? modelKey(modelId) : card.dataset.nodeId;
        this.gesture = { type: 'select', start, nodeId, taskId, modelId };
        if (nodeId) {
          const item = this.plan.items.get(nodeId);
          const point = this.localPoint(e.clientX, e.clientY);
          this.gesture.offset = { x: (point.x - this.tx) / this.scale - item.x, y: (point.y - this.ty) / this.scale - item.y };
        }
      }
    }

    moveCard(g, e) {
      const item = this.plan.items.get(g.nodeId);
      if (!item || (g.type === 'select' && Math.hypot(e.clientX - g.start.x, e.clientY - g.start.y) < 6)) return;
      this.autoFit = false;
      this.comparison = null;
      this.container.dataset.drag = g.type = 'move';
      const point = this.localPoint(e.clientX, e.clientY);
      g.position = {
        x: Math.round((point.x - this.tx) / this.scale - g.offset.x),
        y: Math.round((point.y - this.ty) / this.scale - g.offset.y)
      };
      Object.assign(item, g.position);
      this.positionCard(item);
      this.drawConnections();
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
      } else if (g.type === 'select' || g.type === 'move') this.moveCard(g, e);
      else if (g.type === 'mark') this.markOverlay(this.region(g, e.clientX, e.clientY), true);
      else if (g.type === 'sketch') {
        const events = e.getCoalescedEvents?.() || [];
        for (const sample of events) this.sampleStroke(g, sample);
        this.sampleStroke(g, e);
        this.previewStroke(g);
      }
    }

    pointerEnd(e, cancelled) {
      if (!this.pointerMap.delete(e.pointerId)) return;
      const g = this.gesture;
      if (!cancelled && (g?.type === 'select' || g?.type === 'move')) this.moveCard(g, e);
      this.resetGesture(cancelled);
      if (!g || cancelled) return;
      if (g.type === 'mark') {
        const ref = this.region(g, e.clientX, e.clientY);
        if (ref.w * g.bounds.width < 4 || ref.h * g.bounds.height < 4) return;
        this.callbacks.onReference?.(ref);
      } else if (g.type === 'sketch') {
        this.sampleStroke(g, e, true);
        this.callbacks.onStroke?.(g.id, g.points);
      } else if (g.type === 'move') {
        if (g.modelId) this.callbacks.onModelMove?.(g.modelId, g.position);
        else this.callbacks.onMove?.(g.nodeId, g.position);
      } else if (g.type === 'select' && Math.hypot(e.clientX - g.start.x, e.clientY - g.start.y) < 6) {
        if (g.nodeId && !g.modelId) this.callbacks.onBase?.(g.nodeId);
        else if (g.taskId) this.callbacks.onTask?.(g.taskId);
      }
    }
  }

  window.StudioBoard = StudioBoard;
})();
