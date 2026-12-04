// AudioWorklet: microphone Float32 at the context rate -> 16 kHz Int16 chunks of ~100 ms.
class PCMRecorder extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.buffer = new Int16Array(1600);
    this.index = 0;
    this.pos = 0;
  }
  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0]) return true;
    const ch = input[0];
    // simple decimation with averaging
    while (this.pos < ch.length) {
      const start = Math.floor(this.pos);
      const end = Math.min(ch.length, Math.floor(this.pos + this.ratio));
      let sum = 0, n = 0;
      for (let i = start; i < Math.max(end, start + 1); i++) { sum += ch[i] || 0; n++; }
      const s = Math.max(-1, Math.min(1, sum / n));
      this.buffer[this.index++] = s < 0 ? s * 0x8000 : s * 0x7fff;
      if (this.index === this.buffer.length) {
        this.port.postMessage(this.buffer.slice().buffer);
        this.index = 0;
      }
      this.pos += this.ratio;
    }
    this.pos -= ch.length;
    return true;
  }
}
registerProcessor('pcm-recorder', PCMRecorder);
