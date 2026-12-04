// AudioWorklet: plays 24 kHz Int16 PCM chunks from the agent; 'clear' drops queued audio on barge-in.
class PCMPlayer extends AudioWorkletProcessor {
  constructor() {
    super();
    this.size = 24000 * 60;           // 60 s ring buffer
    this.buf = new Float32Array(this.size);
    this.read = 0;
    this.write = 0;
    this.port.onmessage = (e) => {
      if (e.data === 'clear') { this.read = this.write; return; }
      const pcm = new Int16Array(e.data);
      for (let i = 0; i < pcm.length; i++) {
        this.buf[this.write] = pcm[i] / 0x8000;
        this.write = (this.write + 1) % this.size;
      }
    };
  }
  process(_inputs, outputs) {
    const out = outputs[0][0];
    for (let i = 0; i < out.length; i++) {
      if (this.read !== this.write) {
        out[i] = this.buf[this.read];
        this.read = (this.read + 1) % this.size;
      } else {
        out[i] = 0;
      }
    }
    return true;
  }
}
registerProcessor('pcm-player', PCMPlayer);
