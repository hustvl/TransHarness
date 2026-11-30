// Evaluated inside the candidate's VM; no host objects cross this boundary.
export class Plugin {
  constructor(name, slot, intervention) {
    if ([name, slot, intervention].some(value => typeof value !== 'string'))
      throw new TypeError('Plugin identity must contain strings');
    Object.defineProperties(this, {
      name: {value: name, enumerable: true},
      slot: {value: slot, enumerable: true},
      intervention: {value: intervention, enumerable: true},
    });
  }
  onEvent(_event) { return null; }
}
export class Effect {
  constructor(kind, text) {
    if (typeof kind !== 'string' || typeof text !== 'string') throw new TypeError('Effect must contain strings');
    this.kind = kind; this.text = text;
  }
}
