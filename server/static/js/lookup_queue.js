export class LookupQueue {
  constructor({
    processItem,
    canProcess = () => true,
    onChange = () => {},
    onError = () => {},
  }) {
    this.processItem = processItem;
    this.canProcess = canProcess;
    this.onChange = onChange;
    this.onError = onError;

    this.active = null;
    this.waiting = [];
    this._draining = false;
  }

  _emit() {
    this.onChange(this.snapshot());
  }

  has(isbn) {
    return Boolean(
      (this.active && this.active.isbn === isbn) ||
        this.waiting.some((item) => item.isbn === isbn)
    );
  }

  enqueue(item) {
    if (this.has(item.isbn)) {
      return {
        accepted: false,
        reason: "duplicate",
        active: this.active,
        waitingCount: this.waiting.length,
      };
    }

    this.waiting.push(item);
    this._emit();
    this.drain();

    return {
      accepted: true,
      queued: this.active !== item,
      active: this.active,
      waitingCount: this.waiting.length,
    };
  }

  remove(isbn) {
    const idx = this.waiting.findIndex((item) => item.isbn === isbn);
    if (idx === -1) {
      return false;
    }
    this.waiting.splice(idx, 1);
    this._emit();
    return true;
  }

  clearWaiting() {
    const count = this.waiting.length;
    if (count === 0) {
      return 0;
    }
    this.waiting = [];
    this._emit();
    return count;
  }

  requeueFront(item) {
    if (!item || this.waiting.some((existing) => existing.isbn === item.isbn)) {
      return false;
    }
    this.waiting.unshift(item);
    this._emit();
    return true;
  }

  snapshot() {
    return {
      active: this.active,
      waiting: [...this.waiting],
    };
  }

  async drain() {
    if (this._draining || this.active) {
      return;
    }
    this._draining = true;
    try {
      while (this.waiting.length > 0) {
        const peek = this.waiting[0];
        if (!this.canProcess(peek)) {
          break;
        }
        const next = this.waiting.shift();
        this.active = next;
        this._emit();
        try {
          await this.processItem(next);
        } catch (err) {
          this.onError(err, next);
        } finally {
          this.active = null;
          this._emit();
        }
      }
    } finally {
      this._draining = false;
      this._emit();
      if (this.waiting.length > 0 && !this.active && this.canProcess(this.waiting[0])) {
        queueMicrotask(() => this.drain());
      }
    }
  }
}
