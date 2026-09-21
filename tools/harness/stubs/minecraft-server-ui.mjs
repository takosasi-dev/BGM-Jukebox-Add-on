// ゲーム外テスト用の @minecraft/server-ui スタブ。
// テスト側で「どのボタンを押すか」を関数として差し込める。

export const FormCancelationReason = {
  UserBusy: "UserBusy",
  UserClosed: "UserClosed",
};

/** 表示されたフォームの履歴。ボタン構成の検証に使う。 */
export const formLog = [];

let responder = () => ({ canceled: true, cancelationReason: FormCancelationReason.UserClosed });

/**
 * フォームが表示されたときの応答を決める関数を差し込む。
 * `(form, player) => ({ canceled, cancelationReason, selection })`
 */
export function setFormResponder(fn) {
  responder = fn;
}

export function resetForms() {
  formLog.length = 0;
  responder = () => ({ canceled: true, cancelationReason: FormCancelationReason.UserClosed });
}

export class ActionFormData {
  constructor() {
    this.titleText = undefined;
    this.bodyText = undefined;
    this.buttons = [];
  }

  title(text) {
    this.titleText = text;
    return this;
  }

  body(text) {
    this.bodyText = text;
    return this;
  }

  button(label, icon) {
    this.buttons.push({ label, icon });
    return this;
  }

  async show(player) {
    formLog.push({ title: this.titleText, body: this.bodyText, buttons: this.buttons.map((b) => b.label) });
    return responder(this, player);
  }
}

export class ModalFormData {
  constructor() {
    this.titleText = undefined;
    this.controls = [];
  }

  title(text) {
    this.titleText = text;
    return this;
  }

  /** server-ui 2.0 の形（options オブジェクト）に合わせている。 */
  slider(label, minimumValue, maximumValue, options = {}) {
    this.controls.push({
      type: "slider",
      label,
      minimumValue,
      maximumValue,
      valueStep: options.valueStep,
      defaultValue: options.defaultValue,
    });
    return this;
  }

  toggle(label, options = {}) {
    this.controls.push({ type: "toggle", label, defaultValue: options.defaultValue });
    return this;
  }

  textField(label, placeholder, options = {}) {
    this.controls.push({
      type: "textField",
      label,
      placeholder,
      defaultValue: options.defaultValue,
    });
    return this;
  }

  /** 既定値の鍵はドロップダウンだけ `defaultValueIndex`（server-ui 2.0）。 */
  dropdown(label, items, options = {}) {
    this.controls.push({ type: "dropdown", label, items, defaultValue: options.defaultValueIndex });
    return this;
  }

  async show(player) {
    formLog.push({
      title: this.titleText,
      modal: true,
      controls: this.controls.map((c) => ({ ...c })),
      // 何も指定しなければ既定値がそのまま返る、という実機の挙動に寄せる
      defaults: this.controls.map((c) => c.defaultValue),
    });
    return responder(this, player);
  }
}

/**
 * server-ui の古い版を模したスライダー（位置引数）。
 * 引数の形が食い違ったときにボタン選択へ落ちるかを検証するために使う。
 */
export function breakModalSliders() {
  ModalFormData.prototype.slider = function slider(label, min, max, valueStep, defaultValue) {
    if (typeof valueStep === "object") {
      throw new TypeError("slider: valueStep must be a number");
    }
    this.controls.push({ type: "slider", label, min, max, valueStep, defaultValue });
    return this;
  };
}

const originalSlider = ModalFormData.prototype.slider;

export function restoreModalSliders() {
  ModalFormData.prototype.slider = originalSlider;
}

export class MessageFormData {
  constructor() {
    this.buttons = [];
  }
  title(text) {
    this.titleText = text;
    return this;
  }
  body(text) {
    this.bodyText = text;
    return this;
  }
  button1(label) {
    this.buttons.push(label);
    return this;
  }
  button2(label) {
    this.buttons.push(label);
    return this;
  }
  async show(player) {
    formLog.push({ title: this.titleText, body: this.bodyText, buttons: [...this.buttons] });
    return responder(this, player);
  }
}
