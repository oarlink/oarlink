// SPDX-License-Identifier: GPL-3.0-only
// What TypeScript can't know about the pages' scripts by itself (check_types.mjs). The scripts stay plain
// JavaScript; nothing here is sent to a browser.

declare function tr(text: string, quiet?: boolean): string; // lang.js
declare function toLogin(): void; // to-login.js

// What one script puts on window for another
interface Window {
  oarlinkCatalog: any;
  oarlinkLanguages: Record<string, string>;
  oarlinkLang: any;
  oarlinkNav: any;
  oarlinkTheme: any;
  tr: (text: string, quiet?: boolean) => string;
  toLogin: () => void;
  settingsFields: any;
  radioAdapters: any;
  applyRules: () => void;
  fillForm: (...args: any[]) => Promise<any>;
  drawLinks: (...args: any[]) => any;
  restartWaits: (keys?: string[]) => void;
  saveUnanswered: () => void;
  webkitAudioContext: typeof AudioContext; // older Safari
}

// An element looked up in the page can be of any kind: its own properties are not checked
interface Document {
  getElementById(id: string): any;
  webkitFullscreenElement: Element | null;
  webkitFullscreenEnabled: boolean;
  webkitExitFullscreen: () => void;
}
interface ParentNode {
  querySelector(what: string): any;
  querySelectorAll(what: string): NodeListOf<any>;
}
interface Element {
  inert: boolean;
  closest(what: string): any;
}
interface Navigator {
  audioSession: any; // Safari
}
interface EventTarget {
  closest?(what: string): any; // what was tapped is an element
}
interface HTMLElement {
  webkitRequestFullscreen(): Promise<void>; // older Safari
}
interface WindowEventMap {
  "oarlink-theme": CustomEvent<string>;
}
interface Error {
  status?: number; // of an answer from the Pi
  data?: any;
}
