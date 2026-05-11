// Alpine.js bootstrap factory. Kept dependency-free so this file can ship
// straight to S3 / Vercel without a build step.
function app() {
  return {
    health: {},
    templates: [],
    voices: [],
    jobs: [],
    currentJob: null,
    busy: false,
    poller: null,
    mode: "url",
    manualImagesText: "",
    form: {
      url: "",
      manual: { name: "", price: 0, currency: "VND", images: [], rating: null, sold: null, description: "", url: "" },
      template: "hook_fast",
      voice: "vi-VN-HoaiMyNeural",
      rate: "+0%",
      use_bgm: true,
      bgm_volume: 0.12,
      tone: "trẻ trung, hài hước, FOMO",
      target_duration_sec: 25,
      affiliate_network: "shopee",
    },

    async init() {
      try {
        this.health = await this.$fetch("/api/health");
        this.templates = await this.$fetch("/api/templates");
        const vs = await this.$fetch("/api/voices");
        this.voices = vs.length
          ? vs
          : [{ short_name: "vi-VN-HoaiMyNeural", gender: "Female", locale: "vi-VN" },
             { short_name: "vi-VN-NamMinhNeural", gender: "Male", locale: "vi-VN" }];
        this.jobs = await this.$fetch("/api/jobs");
        if (this.jobs.length) this.currentJob = this.jobs[0];
      } catch (e) {
        console.warn("init failed", e);
      }
    },

    async $fetch(url, opts) {
      const r = await fetch(url, opts);
      if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
      return r.json();
    },

    async generate() {
      if (this.busy) return;
      const payload = { ...this.form };
      if (this.mode === "url") {
        if (!this.form.url.trim()) return;
        payload.manual = null;
      } else {
        if (!this.form.manual.name.trim()) return;
        const images = this.manualImagesText
          .split(/\r?\n/)
          .map((s) => s.trim())
          .filter(Boolean);
        if (!images.length) {
          alert("Cần ít nhất 1 link ảnh sản phẩm.");
          return;
        }
        payload.url = "";
        payload.manual = { ...this.form.manual, images };
      }
      this.busy = true;
      try {
        const job = await this.$fetch("/api/generate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        this.currentJob = job;
        this.startPolling(job.job_id);
      } catch (e) {
        alert("Lỗi: " + e.message);
        this.busy = false;
      }
    },

    startPolling(jobId) {
      if (this.poller) clearInterval(this.poller);
      this.poller = setInterval(async () => {
        try {
          const j = await this.$fetch(`/api/jobs/${jobId}`);
          this.currentJob = j;
          if (j.state === "done" || j.state === "failed") {
            clearInterval(this.poller);
            this.poller = null;
            this.busy = false;
            this.jobs = await this.$fetch("/api/jobs");
          }
        } catch (e) {
          console.warn("poll error", e);
        }
      }, 1500);
    },

    stateEmoji(state) {
      return {
        queued: "🕓",
        scraping: "🔍",
        scripting: "✍️",
        tts: "🎙️",
        rendering: "🎬",
        done: "✅",
        failed: "⚠️",
      }[state] || "⚙️";
    },

    formatPrice(p) {
      if (!p) return "";
      const n = p.price || p.price_min || 0;
      if (!n) return "";
      return new Intl.NumberFormat("vi-VN", { style: "currency", currency: p.currency || "VND" }).format(n);
    },
  };
}
