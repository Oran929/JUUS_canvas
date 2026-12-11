(() => {
  'use strict';

  // Ambient pure-black abyss with sparse halftone dot-matrix marine silhouettes.
  // Renders crisp screen-space grid-aligned micro-dots via kinematic spine SDF + Bayer dithering,
  // so translucent frosted-glass UI components naturally blur creatures swimming underneath.

  const GRID = 4; // Uniform screen-space dot-matrix pitch in CSS pixels
  const BAYER4 = [
    0, 8, 2, 10,
    12, 4, 14, 6,
    3, 11, 1, 9,
    15, 7, 13, 5
  ];

  // Creature species definitions: normalized spine width profiles + fin geometry
  const SPECIES = {
    hammerhead: {
      length: 300,
      segments: 16,
      speed: 22,
      swimFreq: 1.55,
      swimAmp: 0.28,
      turnRate: 0.16,
      bodyRadius(u) {
        // u in [0..1] from snout (0) to tail tip (1)
        if (u < 0.08) return 0.16 + u * 1.4;
        if (u < 0.34) return 0.27 + Math.sin(((u - 0.08) / 0.26) * Math.PI * 0.5) * 0.14;
        return Math.max(0.035, 0.41 * Math.pow(1 - (u - 0.34) / 0.66, 1.38));
      },
      extras(u, vSigned, len) {
        // Hammerhead cephalofoil near snout (u ~ 0.03..0.11)
        const v = Math.abs(vSigned);
        if (u > 0.025 && u < 0.115) {
          const lobe = Math.sin(((u - 0.025) / 0.09) * Math.PI);
          const span = 0.56 * lobe * (len * 0.22);
          const dist = v - span;
          if (dist < 0) return Math.min(1, (-dist) / (len * 0.06) + 0.35);
        }
        // Swept pectoral fins (u ~ 0.24..0.46)
        if (u > 0.23 && u < 0.48) {
          const t = (u - 0.23) / 0.25;
          const reach = Math.sin(Math.pow(t, 0.72) * Math.PI) * (len * 0.24);
          const sweepBack = v * 0.36;
          const finT = t - sweepBack / (len * 0.35);
          if (finT > 0 && finT < 0.92 && v < reach) {
            return Math.max(0, 0.78 * (1 - v / (reach + 1)) * Math.sin(finT * Math.PI));
          }
        }
        // Small pelvic fins (u ~ 0.56..0.68)
        if (u > 0.56 && u < 0.69) {
          const t = (u - 0.56) / 0.13;
          const reach = Math.sin(t * Math.PI) * (len * 0.085);
          if (v < reach) return 0.58 * (1 - v / (reach + 1));
        }
        // Asymmetric crescent caudal tail fin (u ~ 0.84..1.04)
        if (u > 0.83 && u < 1.03) {
          const t = (u - 0.83) / 0.20;
          const upper = vSigned < 0 ? 1.25 : 0.78;
          const reach = Math.sin(Math.pow(t, 0.65) * Math.PI) * (len * 0.17) * upper;
          const notch = t > 0.42 ? (1 - Math.min(1, (t - 0.42) / 0.55) * 0.65) : 1;
          if (v < reach && v > reach * (1 - notch) * 0.32) {
            return 0.72 * (1 - Math.abs(v / (reach + 1) - 0.55));
          }
        }
        return 0;
      }
    },

    shark: {
      length: 255,
      segments: 15,
      speed: 19,
      swimFreq: 1.4,
      swimAmp: 0.24,
      turnRate: 0.14,
      bodyRadius(u) {
        if (u < 0.14) return Math.pow(u / 0.14, 0.68) * 0.30;
        if (u < 0.38) return 0.30 + Math.sin(((u - 0.14) / 0.24) * Math.PI * 0.5) * 0.12;
        return Math.max(0.03, 0.42 * Math.pow(1 - (u - 0.38) / 0.62, 1.42));
      },
      extras(u, vSigned, len) {
        const v = Math.abs(vSigned);
        // Swept pectoral fins (u ~ 0.25..0.50)
        if (u > 0.24 && u < 0.52) {
          const t = (u - 0.24) / 0.28;
          const reach = Math.sin(Math.pow(t, 0.68) * Math.PI) * (len * 0.22);
          if (v < reach) {
            return 0.76 * (1 - v / (reach + 1)) * Math.sin(t * Math.PI);
          }
        }
        // Subtle pelvic fin (u ~ 0.58..0.70)
        if (u > 0.58 && u < 0.70) {
          const t = (u - 0.58) / 0.12;
          const reach = Math.sin(t * Math.PI) * (len * 0.08);
          if (v < reach) return 0.54 * (1 - v / (reach + 1));
        }
        // Forked tail fin (u ~ 0.84..1.03)
        if (u > 0.84 && u < 1.03) {
          const t = (u - 0.84) / 0.19;
          const reach = Math.sin(Math.pow(t, 0.65) * Math.PI) * (len * 0.16);
          if (v < reach) return 0.72 * (1 - v / (reach + 2));
        }
        return 0;
      }
    },

    ray: {
      length: 215,
      segments: 14,
      speed: 15,
      swimFreq: 1.15,
      swimAmp: 0.18,
      turnRate: 0.13,
      bodyRadius(u) {
        if (u < 0.15) return Math.pow(u / 0.15, 0.75) * 0.26;
        if (u < 0.55) return 0.26 * (1 - ((u - 0.15) / 0.40) * 0.55);
        return Math.max(0.018, 0.12 * Math.pow(1 - (u - 0.55) / 0.45, 1.8));
      },
      extras(u, vSigned, len) {
        const v = Math.abs(vSigned);
        // Wide graceful manta wings (u ~ 0.10..0.56)
        if (u > 0.08 && u < 0.58) {
          const t = (u - 0.08) / 0.50;
          const profile = Math.sin(Math.pow(t, 0.75) * Math.PI);
          const reach = profile * (len * 0.42);
          if (v < reach) {
            return 0.74 * Math.pow(1 - v / (reach + 1), 0.72) * (0.45 + 0.55 * profile);
          }
        }
        return 0;
      }
    }
  };

  class AmbientCreature {
    constructor(specName, seed, width, height, startPos) {
      this.spec = SPECIES[specName];
      this.specName = specName;
      this.scale = 0.88 + (seed % 5) * 0.06;
      this.length = this.spec.length * this.scale;
      this.segLen = this.length / (this.spec.segments - 1);
      this.phase = seed * 2.13;
      this.wanderPhase = seed * 3.71;
      this.angle = startPos.angle;
      this.baseAlpha = startPos.alpha ?? 0.62;
      this.spine = [];
      for (let i = 0; i < this.spec.segments; i++) {
        this.spine.push({
          x: startPos.x - Math.cos(this.angle) * i * this.segLen,
          y: startPos.y - Math.sin(this.angle) * i * this.segLen
        });
      }
      this.wakes = [];
      this.wakeTimer = 0;
      this.seedWake(width, height);
    }

    seedWake() {
      // Pre-populate a few gentle drifting dot wakes behind the tail on initial load
      const tail = this.spine[this.spine.length - 1];
      const backX = -Math.cos(this.angle);
      const backY = -Math.sin(this.angle);
      for (let i = 1; i <= 10; i++) {
        const spread = (Math.sin(i * 2.7 + this.phase) * 14);
        this.wakes.push({
          x: tail.x + backX * i * 11 + (-backY) * spread,
          y: tail.y + backY * i * 11 + backX * spread,
          vx: backX * 2 + (Math.random() - 0.5) * 3,
          vy: backY * 2 + (Math.random() - 0.5) * 3,
          life: 1 - i / 11,
          maxLife: 4.5 + Math.random() * 2.5
        });
      }
    }

    update(dt, time, width, height) {
      // Smooth irregular wandering curve
      const wander =
        Math.sin(time * 0.23 + this.wanderPhase) * 0.55 +
        Math.sin(time * 0.11 + this.wanderPhase * 1.9) * 0.45;
      this.angle += wander * this.spec.turnRate * dt;

      // Soft boundary steering so creatures mostly cruise across the visible viewport
      const margin = 120;
      const head = this.spine[0];
      if (head.x < -margin || head.x > width + margin || head.y < -margin || head.y > height + margin) {
        const target = Math.atan2(height * 0.5 - head.y, width * 0.5 - head.x);
        let diff = target - this.angle;
        while (diff > Math.PI) diff -= Math.PI * 2;
        while (diff < -Math.PI) diff += Math.PI * 2;
        this.angle += diff * 0.55 * dt;
      }

      const speed = this.spec.speed * this.scale;
      const swimOffset = Math.sin(time * this.spec.swimFreq + this.phase) * 0.14;
      const moveAngle = this.angle + swimOffset;
      head.x += Math.cos(moveAngle) * speed * dt;
      head.y += Math.sin(moveAngle) * speed * dt;

      // Follow-the-leader articulated spine with traveling swimming wave
      for (let i = 1; i < this.spine.length; i++) {
        const prev = this.spine[i - 1];
        const curr = this.spine[i];
        const u = i / (this.spine.length - 1);
        const dx = curr.x - prev.x;
        const dy = curr.y - prev.y;
        const baseTheta = Math.atan2(dy, dx);
        const wave = Math.sin(time * this.spec.swimFreq * 1.5 - u * 4.4 + this.phase) *
          this.spec.swimAmp * u * u * 0.24;
        const theta = baseTheta + wave * dt * 8;
        curr.x = prev.x + Math.cos(theta) * this.segLen;
        curr.y = prev.y + Math.sin(theta) * this.segLen;
      }

      // Emit delicate sparse dot-matrix water ripples from tail and flanks
      this.wakeTimer += dt;
      if (this.wakeTimer > 0.22) {
        this.wakeTimer = 0;
        const tail = this.spine[this.spine.length - 1];
        const mid = this.spine[Math.floor(this.spine.length * 0.45)];
        const emitter = Math.random() < 0.72 ? tail : mid;
        const jitter = Math.random() < 0.72 ? 12 : 28;
        this.wakes.push({
          x: emitter.x + (Math.random() - 0.5) * jitter,
          y: emitter.y + (Math.random() - 0.5) * jitter,
          vx: (Math.random() - 0.5) * 4,
          vy: (Math.random() - 0.5) * 4,
          life: 1,
          maxLife: 4.0 + Math.random() * 3.0
        });
        if (this.wakes.length > 26) this.wakes.shift();
      }

      for (let i = this.wakes.length - 1; i >= 0; i--) {
        const w = this.wakes[i];
        w.x += w.vx * dt;
        w.y += w.vy * dt;
        w.life -= dt / w.maxLife;
        if (w.life <= 0) this.wakes.splice(i, 1);
      }
    }

    draw(ctx, width, height, offsetX, offsetY) {
      // Compute screen-space bounding box of spine + fin reach
      const pad = this.length * 0.34;
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      const pts = this.spine.map(p => {
        const x = p.x + offsetX;
        const y = p.y + offsetY;
        if (x < minX) minX = x;
        if (y < minY) minY = y;
        if (x > maxX) maxX = x;
        if (y > maxY) maxY = y;
        return { x, y };
      });

      minX = Math.max(0, Math.floor((minX - pad) / GRID) * GRID);
      minY = Math.max(0, Math.floor((minY - pad) / GRID) * GRID);
      maxX = Math.min(width, Math.ceil((maxX + pad) / GRID) * GRID);
      maxY = Math.min(height, Math.ceil((maxY + pad) / GRID) * GRID);

      // Draw drifting sparse dot-matrix wake specks first
      for (const w of this.wakes) {
        const gx = Math.round((w.x + offsetX) / GRID) * GRID;
        const gy = Math.round((w.y + offsetY) / GRID) * GRID;
        if (gx < 0 || gx > width || gy < 0 || gy > height) continue;
        const a = Math.max(0, w.life) * 0.32 * this.baseAlpha;
        if (a < 0.03) continue;
        ctx.fillStyle = `rgba(148, 160, 178, ${a.toFixed(3)})`;
        ctx.fillRect(gx, gy, 1.5, 1.5);
      }

      if (minX >= maxX || minY >= maxY) return;

      const segCount = pts.length - 1;
      const bodyMaxR = this.length * 0.135;

      // Precompute segment vectors for fast closest-point projection
      const segs = new Array(segCount);
      for (let i = 0; i < segCount; i++) {
        const ax = pts[i].x, ay = pts[i].y;
        const dx = pts[i + 1].x - ax, dy = pts[i + 1].y - ay;
        const len2 = dx * dx + dy * dy || 1;
        segs[i] = { ax, ay, dx, dy, len2, len: Math.sqrt(len2) };
      }

      // Sample uniform screen-space pixel-dot grid & apply Bayer 4x4 halftone dithering
      for (let py = minY; py <= maxY; py += GRID) {
        const by = ((py / GRID) & 3) * 4;
        for (let px = minX; px <= maxX; px += GRID) {
          let bestDist2 = Infinity;
          let bestU = 0;
          let bestSigned = 0;

          for (let i = 0; i < segCount; i++) {
            const s = segs[i];
            const vx = px - s.ax;
            const vy = py - s.ay;
            let t = (vx * s.dx + vy * s.dy) / s.len2;
            if (t < 0) t = 0;
            else if (t > 1) t = 1;
            const cx = s.ax + s.dx * t;
            const cy = s.ay + s.dy * t;
            const ex = px - cx;
            const ey = py - cy;
            const d2 = ex * ex + ey * ey;
            if (d2 < bestDist2) {
              bestDist2 = d2;
              bestU = (i + t) / segCount;
              // Signed perpendicular side relative to spine tangent
              const cross = s.dx * ey - s.dy * ex;
              bestSigned = (cross < 0 ? -1 : 1) * Math.sqrt(d2);
            }
          }

          const dist = Math.sqrt(bestDist2);
          const bodyR = this.spec.bodyRadius(bestU) * bodyMaxR;
          let density = 0;
          if (dist < bodyR) {
            const radial = 1 - dist / (bodyR + 0.001);
            // Soft ridge highlight along dorsal spine, feathery edge falloff
            density = Math.pow(radial, 0.58) * (0.94 - bestU * 0.25);
          }

          const finDensity = this.spec.extras(bestU, bestSigned, this.length);
          if (finDensity > density) density = finDensity;

          if (density <= 0.04) continue;

          // Ordered Bayer 4x4 halftone dithering creates the exact poetic stippled dot-matrix look
          const bx = (px / GRID) & 3;
          const threshold = (BAYER4[by + bx] + 0.5) / 16;
          if (density < threshold * 0.92) continue;

          // Subtle luminance tiers (from faint charcoal dust to crisp silver-gray halftone dot)
          const strength = Math.min(1, (density - threshold * 0.45) * 1.45);
          const alpha = (0.14 + strength * 0.56) * this.baseAlpha;
          const dotSize = strength > 0.62 ? 2.1 : (strength > 0.3 ? 1.65 : 1.25);
          const tone = Math.round(138 + strength * 58);
          ctx.fillStyle = `rgba(${tone - 8}, ${tone}, ${tone + 14}, ${alpha.toFixed(3)})`;
          ctx.fillRect(px, py, dotSize, dotSize);
        }
      }
    }
  }

  class AmbientAbyss {
    constructor(canvas) {
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d', { alpha: false });
      this.width = 0;
      this.height = 0;
      this.dpr = 1;
      this.parallaxX = 0;
      this.parallaxY = 0;
      this.creatures = [];
      this.lastTime = 0;
      this.running = false;
      this.reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches || false;

      this.resize();
      this.initCreatures();
      this.drawFrame(0);

      window.addEventListener('resize', () => this.resize());
      document.addEventListener('visibilitychange', () => {
        if (!document.hidden && !this.reducedMotion) {
          this.lastTime = performance.now();
        }
      });

      if (!this.reducedMotion) {
        this.running = true;
        this.lastTime = performance.now();
        requestAnimationFrame((t) => this.loop(t));
      }
    }

    resize() {
      this.width = window.innerWidth;
      this.height = window.innerHeight;
      this.dpr = Math.min(window.devicePixelRatio || 1, 2);
      this.canvas.width = Math.round(this.width * this.dpr);
      this.canvas.height = Math.round(this.height * this.dpr);
      this.canvas.style.width = this.width + 'px';
      this.canvas.style.height = this.height + 'px';
      this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      if (this.reducedMotion && this.creatures.length) this.drawFrame(0);
    }

    initCreatures() {
      const w = Math.max(this.width, 1280);
      const h = Math.max(this.height, 760);
      // 3 sparse, graceful dithered marine silhouettes positioned to echo the concept composition:
      // 1. Upper-center curving hammerhead
      // 2. Lower-left gliding shark near the frosted bottom dock
      // 3. Right-side graceful ray/swimmer drifting behind/near the right frosted Agent panel
      this.creatures = [
        new AmbientCreature('hammerhead', 1.7, w, h, { x: w * 0.44, y: h * 0.16, angle: -0.22, alpha: 0.72 }),
        new AmbientCreature('shark', 4.3, w, h, { x: w * 0.34, y: h * 0.84, angle: -0.28, alpha: 0.64 }),
        new AmbientCreature('ray', 7.1, w, h, { x: w * 0.72, y: h * 0.64, angle: -0.58, alpha: 0.60 })
      ];
    }

    setParallax(tx, ty) {
      // Gentle depth parallax (6% of canvas pan) so the pure-black abyss feels infinite
      this.parallaxX = (tx * 0.06) % (this.width + 240);
      this.parallaxY = (ty * 0.06) % (this.height + 240);
    }

    drawFrame(dt) {
      const ctx = this.ctx;
      ctx.fillStyle = '#000000';
      ctx.fillRect(0, 0, this.width, this.height);

      const time = performance.now() * 0.001;
      for (const creature of this.creatures) {
        if (dt > 0) creature.update(dt, time, this.width, this.height);
        creature.draw(ctx, this.width, this.height, this.parallaxX * 0.35, this.parallaxY * 0.35);
      }
    }

    loop(now) {
      if (!this.running) return;
      if (!document.hidden) {
        const dt = Math.min(0.05, Math.max(0.001, (now - this.lastTime) / 1000));
        this.lastTime = now;
        this.drawFrame(dt);
      }
      requestAnimationFrame((t) => this.loop(t));
    }
  }

  window.AmbientAbyss = AmbientAbyss;
})();
