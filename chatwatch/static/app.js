// The staff app: sign in with the retail system's Clerk account, see who is
// waiting and what they wrote, take a chat (On it), open it in WhatsApp, see
// the numbers, change the shop's alert settings, and receive alerts.
// Plain browser JavaScript, no build step. It follows serp's design language
// (app.css) and its text rules: sentence case, no em dash, no middle-dot lists,
// "nothing" drawn as a quiet hyphen. Anything that came from a customer is
// escaped before it touches the page.
"use strict";

const C = window.CHATWATCH || {};
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const TZ = C.businessTz || "Asia/Karachi";

// Solar icons, Linear style, exactly as serp/src/components/icons/index.ts
// renders them (stroke 1.8, 24 viewBox, currentColor).
const G = (body, join = "") => `<g fill="none" stroke="currentColor" stroke-linecap="round" ${join}stroke-width="1.8">${body}</g>`;
const ICONS = {
  chat: G('<path d="M22 12C22 17.5228 17.5228 22 12 22C10.4003 22 8.88837 21.6244 7.54753 20.9565C7.19121 20.7791 6.78393 20.72 6.39939 20.8229L4.17335 21.4185C3.20701 21.677 2.32295 20.793 2.58151 19.8267L3.17712 17.6006C3.28001 17.2161 3.22094 16.8088 3.04346 16.4525C2.37562 15.1116 2 13.5997 2 12C2 6.47715 6.47715 2 12 2C17.5228 2 22 6.47715 22 12Z"/><path stroke-linejoin="round" d="M8 12H8.009M11.991 12H12M15.991 12H16"/>'),
  chart: G('<path stroke-linejoin="round" d="M3 22H21"/><path d="M5 19C4.05719 19 3.58579 19 3.29289 18.7071C3 18.4142 3 17.9428 3 17V11C3 10.0572 3 9.58579 3.29289 9.29289C3.58579 9 4.05719 9 5 9C5.94281 9 6.41421 9 6.70711 9.29289C7 9.58579 7 10.0572 7 11V17C7 17.9428 7 18.4142 6.70711 18.7071C6.41421 19 5.94281 19 5 19Z"/><path d="M12 19C11.0572 19 10.5858 19 10.2929 18.7071C10 18.4142 10 17.9428 10 17V7C10 6.05719 10 5.58579 10.2929 5.29289C10.5858 5 11.0572 5 12 5C12.9428 5 13.4142 5 13.7071 5.29289C14 5.58579 14 6.05719 14 7V17C14 17.9428 14 18.4142 13.7071 18.7071C13.4142 19 12.9428 19 12 19Z"/><path d="M19 19C18.0572 19 17.5858 19 17.2929 18.7071C17 18.4142 17 17.9428 17 17V4C17 3.05719 17 2.58579 17.2929 2.29289C17.5858 2 18.0572 2 19 2C19.9428 2 20.4142 2 20.7071 2.29289C21 2.58579 21 3.05719 21 4V17C21 17.9428 21 18.4142 20.7071 18.7071C20.4142 19 19.9428 19 19 19Z"/>'),
  team: G('<circle cx="12" cy="6" r="4"/><path d="M18 9C19.6569 9 21 7.88071 21 6.5C21 5.11929 19.6569 4 18 4"/><path d="M6 9C4.34315 9 3 7.88071 3 6.5C3 5.11929 4.34315 4 6 4"/><ellipse cx="12" cy="17" rx="6" ry="4"/><path d="M20 19C21.7542 18.6153 23 17.6411 23 16.5C23 15.3589 21.7542 14.3847 20 14"/><path d="M4 19C2.24575 18.6153 1 17.6411 1 16.5C1 15.3589 2.24575 14.3847 4 14"/>'),
  user: G('<circle cx="12" cy="6" r="4"/><ellipse cx="12" cy="17" rx="7" ry="4"/>'),
  clock: G('<circle cx="12" cy="12" r="10"/><path stroke-linejoin="round" d="M12 8V12L14.5 14.5"/>'),
  bell: G('<path d="M18.7491 9.70957V9.00496C18.7491 5.13623 15.7274 2 12 2C8.27256 2 5.25087 5.13623 5.25087 9.00496V9.70957C5.25087 10.5552 5.00972 11.3818 4.5578 12.0854L3.45036 13.8095C2.43882 15.3843 3.21105 17.5249 4.97036 18.0229C9.57274 19.3257 14.4273 19.3257 19.0296 18.0229C20.789 17.5249 21.5612 15.3843 20.5496 13.8095L19.4422 12.0854C18.9903 11.3818 18.7491 10.5552 18.7491 9.70957Z"/><path d="M7.5 19C8.15503 20.7478 9.92246 22 12 22C14.0775 22 15.845 20.7478 16.5 19"/>'),
  checkCircle: G('<circle cx="12" cy="12" r="10"/><path stroke-linejoin="round" d="M8.5 12.5L10.5 14.5L15.5 9.5"/>'),
  check: '<path fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M5 13L9 17L19 7"/>',
  phone: '<path fill="none" stroke="currentColor" stroke-linecap="round" stroke-width="1.8" d="M20.0011 19.254C19.6399 19.6343 19.1917 19.9122 18.6763 19.9631C17.0468 20.1239 13.0621 19.9462 8.81536 15.4752C4.81072 11.259 4.09304 7.64546 4.00289 5.96594C3.96765 5.30945 4.25823 4.71766 4.69185 4.26114L6.26145 2.60864C7.13596 1.68795 8.61028 1.8305 9.37326 2.90961L10.6342 4.6931C11.2507 5.56497 11.1841 6.75924 10.4775 7.50311L10.1907 7.80507C10.1907 7.80507 9.10812 8.94484 12.0631 12.0559C15.0181 15.167 16.1007 14.0272 16.1007 14.0272L16.5562 13.5477C17.1858 12.8848 18.1672 12.7486 18.9728 13.2123L20.8833 14.312C22.1102 15.0182 22.3806 16.7489 21.4217 17.7584L20.0011 19.254Z"/>',
  logout: G('<path d="M9.00195 7C9.01406 4.82497 9.11051 3.64706 9.87889 2.87868C10.7576 2 12.1718 2 15.0002 2L16.0002 2C18.8286 2 20.2429 2 21.1215 2.87868C22.0002 3.75736 22.0002 5.17157 22.0002 8L22.0002 16C22.0002 18.8284 22.0002 20.2426 21.1215 21.1213C20.2429 22 18.8286 22 16.0002 22H15.0002C12.1718 22 10.7576 22 9.87889 21.1213C9.11051 20.3529 9.01406 19.175 9.00195 17"/><path stroke-linejoin="round" d="M15 12L2 12M5.5 15L2 12L5.5 9"/>'),
  info: G('<circle cx="12" cy="12" r="10"/><path d="M12 17V11"/><path stroke-linejoin="round" d="M12 8H12.0001"/>'),
  alert: G('<circle cx="12" cy="12" r="10"/><path d="M12 7V13"/><path stroke-linejoin="round" d="M12 16H12.0001"/>'),
  eye: G('<path d="M12 4C7.81811 4 4.97196 6.49956 3.27489 8.70433C2.42496 9.80853 2 10.3606 2 12C2 13.6394 2.42496 14.1915 3.27489 15.2957C4.97196 17.5004 7.81811 20 12 20C16.1819 20 19.028 17.5004 20.7251 15.2957C21.575 14.1915 22 13.6394 22 12C22 10.3606 21.575 9.80853 20.7251 8.70433C19.028 6.49956 16.1819 4 12 4Z"/><path d="M15 12C15 13.6569 13.6569 15 12 15C10.3431 15 9 13.6569 9 12C9 10.3431 10.3431 9 12 9C13.6569 9 15 10.3431 15 12Z"/>'),
  eyeOff: '<path fill="none" stroke="currentColor" stroke-linecap="round" stroke-width="1.8" d="M2 7C2 7 2.94141 9.19661 5 11.1288C6.61629 12.6459 8.92126 14 12 14M22 7C22 7 21.0586 9.19661 19 11.1288C18.0872 11.9856 16.9547 12.7904 15.5872 13.3287C14.5334 13.7435 13.34 14 12 14M12 14V16.5M5 11.1288L3.5 12.6288M15.5872 13.3287L17 15.5M19 11.1288L20.5 12.6288M8.41281 13.3287L7 15.5"/>',
  userX: G('<circle cx="12" cy="6" r="4"/><path stroke-linejoin="round" d="M15.666 16.6667L16.9995 18.0002M16.9995 18.0002L18.3327 19.3333M16.9995 18.0002L18.333 16.6667M16.9995 18.0002L15.6663 19.3333"/><path d="M21 18C21 20.2091 19.2091 22 17 22C15.8869 22 14.8799 21.5453 14.1548 20.8115C13.4408 20.089 13 19.096 13 18C13 15.8976 14.6221 14.174 16.683 14.0124C16.7876 14.0042 16.8933 14 17 14C19.2091 14 21 15.7909 21 18Z"/><path d="M16.683 14.0124C15.4431 13.3838 13.8093 13.0019 12.019 13.0019C8.14253 13.0019 5 14.7924 5 17.001C5 19.2096 8.14253 21 12.019 21C12.7637 21 13.4813 20.9339 14.1548 20.8115"/>'),
  sun: '<g fill="none" stroke="currentColor" stroke-linecap="round" stroke-width="1.8"><circle cx="12" cy="12" r="5"/><path d="M12 2V4"/><path d="M12 20V22"/><path d="M4 12L2 12"/><path d="M22 12L20 12"/><path d="M19.7773 4.22217L17.5553 6.25375"/><path d="M4.22266 4.22217L6.44467 6.25375"/><path d="M6.44531 17.5557L4.22309 19.7779"/><path d="M19.7773 19.7778L17.5553 17.5555"/></g>',
  moon: '<path fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M12 22C17.5228 22 22 17.5228 22 12C22 11.5373 21.3065 11.4608 21.0672 11.8568C19.9289 13.7406 17.8615 15 15.5 15C11.9101 15 9 12.0899 9 8.5C9 6.13845 10.2594 4.07105 12.1432 2.93276C12.5392 2.69347 12.4627 2 12 2C6.47715 2 2 6.47715 2 12C2 17.5228 6.47715 22 12 22Z"/>',
  // Added for the chat screen, settings and dialogs: serp's ChevronLeft, X, Play, Pause, FileText,
  // MapPin, ExternalLink, GearSix, CalendarOff, Plus, Megaphone, ImageOff, CheckCheck, History, HandHelping, Camera.
  next: "<path fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"1.8\" d=\"M9 5L15 12L9 19\"/>",
  back: "<path fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"1.8\" d=\"M15 5L9 12L15 19\"/>",
  close: "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-width=\"1.8\"><path d=\"M19.0068 5L5.00684 19\"/><path d=\"M19 19L5 5\"/></g>",
  play: "<path fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-width=\"1.8\" d=\"M3 5.0329L3 18.9671C3 21.2763 5.53435 22.736 7.59662 21.6145L20.4086 14.6474C22.5305 13.4935 22.5305 10.5065 20.4086 9.35258L7.59661 2.38548C5.53435 1.26402 3 2.72368 3 5.0329Z\"/>",
  pause: "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-width=\"1.8\"><path d=\"M6 22C4.11438 22 3.17157 22 2.58579 21.4142C2 20.8284 2 19.8856 2 18V6C2 4.11438 2 3.17157 2.58579 2.58579C3.17157 2 4.11438 2 6 2C7.88562 2 8.82843 2 9.41421 2.58579C10 3.17157 10 4.11438 10 6V18C10 19.8856 10 20.8284 9.41421 21.4142C8.82843 22 7.88562 22 6 22Z\"/><path d=\"M18 22C16.1144 22 15.1716 22 14.5858 21.4142C14 20.8284 14 19.8856 14 18V6C14 4.11438 14 3.17157 14.5858 2.58579C15.1716 2 16.1144 2 18 2C19.8856 2 20.8284 2 21.4142 2.58579C22 3.17157 22 4.11438 22 6V18C22 19.8856 22 20.8284 21.4142 21.4142C20.8284 22 19.8856 22 18 22Z\"/></g>",
  file: "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-width=\"1.8\"><path d=\"M11 22H13C16.7712 22 18.6569 22 19.8284 20.8284C21 19.6569 21 17.7712 21 14V10C21 6.22876 21 4.34315 19.8284 3.17157C18.6569 2 16.7712 2 13 2H11C7.22876 2 5.34315 2 4.17157 3.17157C3 4.34315 3 6.22876 3 10V14C3 17.7712 3 19.6569 4.17157 20.8284C5.34315 22 7.22876 22 11 22Z\"/><path d=\"M8 12H16\"/><path d=\"M8 8H16\"/><path d=\"M8 16H13\"/></g>",
  pin: "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-width=\"1.8\"><path d=\"M13.4629 21.6744C12.5343 22.1085 11.4657 22.1085 10.5371 21.6744C6.55332 19.8124 4 14.6055 4 10.1433C4 5.64588 7.58172 2 12 2C16.4183 2 20 5.64588 20 10.1433C20 14.6055 17.4467 19.8124 13.4629 21.6744Z\"/><circle cx=\"12\" cy=\"10\" r=\"3\"/></g>",
  external: "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-width=\"1.8\"><path stroke-linejoin=\"round\" d=\"M9 15L15 9M15 13.5V9H10.5\"/><path d=\"M12 22C7.28595 22 4.92893 22 3.46447 20.5355C2 19.0711 2 16.714 2 12C2 7.28595 2 4.92893 3.46447 3.46447C4.92893 2 7.28595 2 12 2C16.714 2 19.0711 2 20.5355 3.46447C22 4.92893 22 7.28595 22 12C22 16.714 22 19.0711 20.5355 20.5355C19.0711 22 16.714 22 12 22Z\"/></g>",
  gear: "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-width=\"1.8\"><circle cx=\"12\" cy=\"12\" r=\"3\"/><path d=\"M12.0005 2C12.9324 2 13.3983 2 13.7658 2.15224C14.2559 2.35523 14.6452 2.74458 14.8482 3.23463C14.9409 3.45833 14.9772 3.71848 14.9914 4.09794C15.0122 4.65566 15.2982 5.17191 15.7816 5.45096C16.2649 5.73002 16.855 5.71959 17.3484 5.4588C17.6841 5.28136 17.9276 5.18269 18.1676 5.15109C18.6935 5.08185 19.2254 5.22436 19.6462 5.54727C19.9618 5.78945 20.1948 6.19297 20.6607 7C21.1267 7.80703 21.3596 8.21055 21.4116 8.60497C21.4808 9.13087 21.3383 9.66273 21.0154 10.0835C20.868 10.2757 20.6608 10.4371 20.3392 10.6392C19.8667 10.9361 19.5626 11.4418 19.5626 11.9999C19.5626 12.558 19.8666 13.0639 20.3392 13.3608C20.6607 13.5628 20.8679 13.7243 21.0153 13.9164C21.3382 14.3372 21.4807 14.8691 21.4115 15.395C21.3595 15.7894 21.1266 16.1929 20.6606 16.9999C20.1947 17.807 19.9617 18.2105 19.6461 18.4527C19.2253 18.7756 18.6934 18.9181 18.1675 18.8488C17.9275 18.8172 17.6841 18.7186 17.3484 18.5412C16.8549 18.2804 16.2648 18.2699 15.7815 18.549C15.2982 18.8281 15.0122 19.3443 14.9914 19.902C14.9772 20.2815 14.9409 20.5417 14.8482 20.7654C14.6452 21.2554 14.2559 21.6448 13.7658 21.8478C13.3983 22 12.9324 22 12.0005 22C11.0686 22 10.6027 22 10.2351 21.8478C9.74505 21.6448 9.35571 21.2554 9.15272 20.7654C9.06006 20.5417 9.0238 20.2815 9.0096 19.9021C8.98874 19.3443 8.70273 18.8281 8.21939 18.549C7.73605 18.27 7.14596 18.2804 6.65253 18.5412C6.31681 18.7186 6.07338 18.8173 5.83333 18.8489C5.30743 18.9181 4.77557 18.7756 4.35475 18.4527C4.03913 18.2106 3.80616 17.807 3.34022 17C2.87428 16.193 2.64131 15.7894 2.58938 15.395C2.52015 14.8691 2.66266 14.3373 2.98557 13.9165C3.13297 13.7244 3.34013 13.5629 3.66167 13.3608C4.13424 13.0639 4.43832 12.5581 4.43835 12C4.43838 11.4419 4.13429 10.936 3.66167 10.639C3.34019 10.437 3.13305 10.2756 2.98566 10.0835C2.66276 9.66266 2.52025 9.1308 2.58948 8.60491C2.64141 8.21048 2.87438 7.80697 3.34032 6.99993C3.80626 6.1929 4.03923 5.78938 4.35485 5.5472C4.77567 5.22429 5.30753 5.08178 5.83342 5.15102C6.07349 5.18262 6.31693 5.2813 6.65268 5.45876C7.14608 5.71954 7.73612 5.72996 8.21943 5.45093C8.70274 5.17189 8.98875 4.65568 9.0096 4.09799C9.02379 3.7185 9.06005 3.45834 9.15272 3.23463C9.35571 2.74458 9.74505 2.35523 10.2351 2.15224C10.6027 2 11.0686 2 12.0005 2Z\"/></g>",
  calendarOff: "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"1.8\"><path d=\"M10 21.75H14C17.7712 21.75 19.6569 21.75 20.8284 20.5784C22 19.4069 22 17.5212 22 13.75V11.75C22 7.97876 22 6.09315 20.8284 4.92157C19.6569 3.75 17.7712 3.75 14 3.75H10C6.22876 3.75 4.34315 3.75 3.17157 4.92157C2 6.09315 2 7.97876 2 11.75V13.75C2 17.5212 2 19.4069 3.17157 20.5784C4.34315 21.75 6.22876 21.75 10 21.75Z\"/><path d=\"M2.03516 8.75H21.965\"/><path d=\"M7 3.78496V2.25\"/><path d=\"M17 3.78496V2.25\"/><path d=\"M10 17.25L12 15.25M12 15.25L14 13.25M12 15.25L14 17.25M12 15.25L10 13.25\"/></g>",
  plus: "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-width=\"1.8\"><path d=\"M4 12L20 12\"/><path d=\"M12.0204 4L12.0205 20.0003\"/></g>",
  megaphone: "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"1.8\"><path d=\"M4.2319 10.2934C8.4041 9.25311 11.6071 6.80551 13.8407 3.36301C14.4234 2.39321 15.9027 2.53961 16.2172 3.80101L18.9268 14.6683C19.2412 15.9297 18.0038 16.7536 17.034 16.1709C13.4458 14.1798 9.4686 13.5224 5.2963 14.5627C3.7438 14.9498 2.9681 14.3187 2.6294 12.9603C2.2907 11.6019 2.6794 10.6805 4.2319 10.2934Z\"/><path d=\"M6.42627 9.58301L7.56727 14.1596\"/><path d=\"M7.56689 14.1597C7.86619 17.0137 7.57359 19.5602 8.49449 20.7734C9.24569 21.7198 11.0893 21.2601 11.454 19.8294C11.7459 18.5199 11.1652 16.1912 10.866 14.1644\"/><path d=\"M19.5908 5.3999C21.4908 6.7999 22.0908 10.0999 20.7908 12.0999\"/></g>",
  imageOff: "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-width=\"1.8\"><path d=\"M22 12C22 16.714 22 19.0711 20.5355 20.5355C19.0711 22 16.714 22 12 22C7.28595 22 4.92893 22 3.46447 20.5355C2 19.0711 2 16.714 2 12C2 7.28595 2 4.92893 3.46447 3.46447C4.92893 2 7.28595 2 12 2\"/><path d=\"M2 12.4999L3.75159 10.9673C4.66286 10.1699 6.03628 10.2156 6.89249 11.0719L11.1822 15.3616C11.8694 16.0488 12.9512 16.1425 13.7464 15.5837L14.0446 15.3741C15.1888 14.57 16.7369 14.6631 17.7765 15.5987L21 18.4999\"/><path d=\"M22 2.00002L19 5.00001M19 5.00001L16 8M19 5.00001L16 2M19 5.00001L21.9999 7.99998\"/></g>",
  checkRead: "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"1.8\"><path d=\"M4 12.9L7.14286 16.5L15 7.5\"/><path d=\"M20 7.5625L11.4283 16.5625L11 16\"/></g>",
  history: "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"1.8\"><path d=\"M12 8V12L14.5 14.5\"/><path d=\"M4.33776 6.87058L5.60414 5.6042C9.10115 2.10719 14.7996 2.13582 18.3319 5.66816C21.8642 9.2005 21.8929 14.8989 18.3959 18.3959C14.8988 21.8929 9.20044 21.8643 5.6681 18.332C3.57589 16.2397 2.71285 13.3876 3.08355 10.6831M4.32497 4.32503L4.33776 6.87058L6.88331 6.88337\"/></g>",
  hand: "<g fill=\"none\" stroke=\"currentColor\" stroke-width=\"1.8\"><path stroke-linecap=\"round\" stroke-linejoin=\"round\" d=\"M7 4.71476C7 6.19986 8.72593 7.76428 10.1497 8.80219C10.9489 9.38471 11.3484 9.67598 12 9.67598C12.6516 9.67598 13.0512 9.38472 13.8503 8.8022C15.2741 7.7643 17 6.19988 17 4.71475C17 2.03759 14.2499 1.03807 12 3.10615C9.75008 1.03807 7 2.03759 7 4.71476Z\"/><path stroke-linecap=\"round\" d=\"M12.7518 17.5326C13.4312 17.5968 14.0435 17.5829 14.5668 17.5292C14.6038 17.5254 14.6403 17.5214 14.6764 17.5172M14.6764 17.5172C14.6399 17.525 14.6033 17.5292 14.5668 17.5292M14.6764 17.5172C14.7962 17.5033 14.911 17.4874 15.0206 17.4699C15.932 17.3245 16.697 16.8375 17.3974 16.3084L19.2046 14.9433C19.8417 14.462 20.7873 14.4619 21.4245 14.943C21.9982 15.3762 22.1736 16.0894 21.8109 16.6707C21.388 17.3487 20.7921 18.216 20.2199 18.7459C19.6469 19.2766 18.7939 19.7504 18.0975 20.0865C17.326 20.4589 16.4738 20.6734 15.6069 20.8138C13.8488 21.0983 12.0166 21.0549 10.2763 20.6964C9.29253 20.4937 8.27079 20.3884 7.25993 20.3884H5M14.6764 17.5172C14.8222 17.486 14.9669 17.396 15.1028 17.2775C15.746 16.7161 15.7866 15.77 15.2285 15.1431C15.0991 14.9977 14.9475 14.8764 14.7791 14.7759C11.9817 13.1074 7.62942 14.3782 5 16.2429\"/><rect width=\"3\" height=\"8\" x=\"2\" y=\"14\" rx=\"1.5\"/></g>",
  gallery: "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-width=\"1.8\"><circle cx=\"12\" cy=\"13\" r=\"3\"/><path d=\"M14.2222 21H9.77778C6.65675 21 5.09624 21 3.97524 20.2646C3.48995 19.9462 3.07328 19.5371 2.74902 19.0607C2 17.9601 2 16.4279 2 13.3636C2 10.2994 2 8.76721 2.74902 7.6666C3.07328 7.19014 3.48995 6.78104 3.97524 6.46268C4.69555 5.99013 5.59733 5.82123 6.978 5.76086C7.63685 5.76086 8.20412 5.27068 8.33333 4.63636C8.52715 3.68489 9.37805 3 10.3663 3H13.6337C14.6219 3 15.4728 3.68489 15.6667 4.63636C15.7959 5.27068 16.3631 5.76086 17.022 5.76086C18.4027 5.82123 19.3044 5.99013 20.0248 6.46268C20.51 6.78104 20.9267 7.19014 21.251 7.6666C22 8.76721 22 10.2994 22 13.3636C22 16.4279 22 17.9601 21.251 19.0607C20.9267 19.5371 20.51 19.9462 20.0248 20.2646C18.9038 21 17.3433 21 14.2222 21Z\"/><path d=\"M19 10H18\"/></g>",
};

function icon(name, cls = "") {
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" focusable="false" aria-hidden="true" class="solar ${cls}">${ICONS[name]}</svg>`;
}

const SPINNER = '<svg class="spinner" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 3a9 9 0 1 0 9 9" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>';

// "Nothing" is drawn one way (serp 21-text): a quiet hyphen, read out as "None".
const NONE = '<span class="none" aria-hidden="true">-</span><span class="sr-only">None</span>';

let clerk = null;
let me = null;
let tab = "waiting";
let days = 7;
let timer = null;

// Loading, sign-in and the approval notice have no shell, like serp's (auth) pages.
const SHELL_LESS = new Set(["loading", "signin", "pending"]);

function show(id) {
  for (const s of document.querySelectorAll(".screen")) s.hidden = s.id !== id;
  document.body.dataset.shell = SHELL_LESS.has(id) ? "none" : "app";
}

function toast(msg, tone = "") {
  const t = $("#toast");
  t.className = `toast rail ${tone}`;
  $(".text", t).textContent = msg;
  t.hidden = false;
  clearTimeout(toast.t);
  toast.t = setTimeout(() => (t.hidden = true), tone === "bad" ? 8000 : 4000);
}

function dur(seconds) {
  if (seconds == null) return NONE;
  let s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  let m = Math.floor(s / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  m = m % 60;
  if (h < 48) return `${h}h ${String(m).padStart(2, "0")}m`;
  return `${Math.floor(h / 24)}d ${h % 24}h`;
}

function clock(iso, withDay = false) {
  if (!iso) return NONE;
  const opts = withDay ? { weekday: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" } : { hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
  return esc(new Date(iso).toLocaleString("en-GB", { ...opts, timeZone: TZ }));
}

function plural(n, word) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

function initials(name) {
  const parts = String(name || "").trim().split(/\s+/).filter(Boolean);
  return esc(((parts[0] || "?")[0] + (parts[1] ? parts[1][0] : "")).toUpperCase());
}

const CHANNEL = { whatsapp: "WhatsApp", instagram: "Instagram" };

// -- appearance (same cookie and values as serp) --------------------------------------

function appearance() {
  return (document.cookie.match(/(?:^|; )stuffeez-theme=(light|dark|system)/) || [])[1] || "light";
}

function setAppearance(value) {
  document.cookie = `stuffeez-theme=${value}; Max-Age=31536000; Path=/; SameSite=Lax`;
  const mode = value === "system" ? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : value;
  document.documentElement.dataset.mode = mode;
  paintChrome();
}

function paintChrome() {
  const dark = document.documentElement.dataset.mode === "dark";
  $("#mode-icon").innerHTML = icon(dark ? "moon" : "sun");
  $("#mode").setAttribute("aria-pressed", String(dark));
  for (const b of document.querySelectorAll("[data-appearance]")) b.classList.toggle("on", b.dataset.appearance === appearance());
}

// -- sign-in ---------------------------------------------------------------------------

function script(src, attrs = {}) {
  return new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.async = true;
    s.crossOrigin = "anonymous";
    for (const [k, v] of Object.entries(attrs)) s.setAttribute(k, v);
    s.src = src;
    s.onload = resolve;
    s.onerror = () => reject(new Error("The sign-in service did not load. Check the phone's connection and try again."));
    document.head.appendChild(s);
  });
}

// Headless clerk-js 6, from the Clerk instance's own frontend API: the retail
// app draws its own sign-in form (serp/src/app/(auth)/sign-in/email-form.tsx)
// rather than Clerk's, and so does this, so no Clerk UI bundle is loaded.
async function loadClerk() {
  await script(`https://${C.clerkFrontendApi}/npm/@clerk/clerk-js@6/dist/clerk.browser.js`, {
    "data-clerk-publishable-key": C.clerkPublishableKey,
  });
  await window.Clerk.load();
  return window.Clerk;
}

// -- the sign-in form: serp's steps, copy and error sentences ----------------------------

const signin = { step: "password", email: "", factor: "email_code", resource: null, error: null, notice: null };

const SECOND_FACTOR_LABELS = {
  email_code: { label: "Code from your email", hint: "Six digits, sent just now." },
  phone_code: { label: "Code from the text message", hint: "Six digits, sent just now." },
  totp: { label: "Code from your authenticator app", hint: "Six digits, it changes every 30 seconds." },
  backup_code: { label: "One of your backup codes", hint: "Each one works once." },
};

// serp/src/app/(auth)/sign-in/flow.ts: Clerk wraps every refusal as
// api_response_error; the real code is errors[0].code. The first three are
// flattened on purpose, so the form never says which emails have accounts.
function describeClerkError(e) {
  const d = (e && e.errors && e.errors[0]) || e || {};
  switch (d.code) {
    case "form_identifier_not_found":
    case "form_password_incorrect":
    case "strategy_for_user_invalid":
      return "That email and password do not match an account.";
    case "form_param_format_invalid":
    case "form_param_nil":
      return "That does not look like an email address.";
    case "too_many_requests":
    case "rate_limit_exceeded":
      return "Too many attempts. Wait a minute and try again.";
    case "form_code_incorrect":
    case "verification_failed":
      return "That code is not right. Check the email and try again.";
    case "verification_expired":
      return "That code has expired. Ask for a new one.";
    case "form_password_pwned":
      return "That password appears in a list of leaked passwords. Pick another.";
    case "form_password_length_too_short":
      return "A password needs at least eight characters.";
    case "session_exists":
      return "You are already signed in on this browser.";
    default:
      return d.longMessage || d.message || "Sign-in was refused.";
  }
}

function field(id, label, input, hint = "") {
  return `<div class="field"><label for="${id}">${label}</label>${input}${hint ? `<p class="hint">${hint}</p>` : ""}</div>`;
}

function textInput(id, attrs) {
  return `<div class="inputwrap"><input id="${id}" ${attrs}></div>`;
}

function passwordInput(id, attrs) {
  return `<div class="inputwrap"><input id="${id}" type="password" ${attrs}>
    <button type="button" class="suffix" tabindex="-1" data-reveal="${id}" aria-label="Show password" aria-pressed="false">${icon("eye", "s16")}</button></div>`;
}

const submitButton = (label) => `<button type="submit" class="btn solid lg block">${label}</button>`;
const backLink = '<button type="button" class="linkbtn" data-signin-step="password">Back to signing in</button>';

function renderSignIn() {
  const s = signin;
  const banners =
    (s.error ? `<div class="banner bad rail" role="alert">${icon("alert")}<div class="text">${esc(s.error)}</div></div>` : "") +
    (s.notice && !s.error ? `<div class="banner info rail">${icon("info")}<div class="text">${esc(s.notice)}</div></div>` : "");
  const email = esc(s.email);
  let body;
  if (s.step === "second-factor") {
    const { label, hint } = SECOND_FACTOR_LABELS[s.factor];
    body = `${field("second-factor", label, textInput("second-factor", `inputmode="${s.factor === "backup_code" ? "text" : "numeric"}" autocomplete="one-time-code" required data-numeric`), hint)}
      ${submitButton("Confirm and sign in")}
      <p class="note">This browser has not signed in before, so there is one more step.</p>${backLink}`;
  } else if (s.step === "forgot") {
    body = `${field("reset-email", "Email", textInput("reset-email", `type="email" autocomplete="email" required value="${email}"`), "Where the code is sent.")}
      ${submitButton("Email me a code")}${backLink}`;
  } else if (s.step === "code") {
    body = `${field("reset-code", "Code from the email", textInput("reset-code", 'inputmode="numeric" autocomplete="one-time-code" required data-numeric'))}
      ${submitButton("Check the code")}${backLink}`;
  } else if (s.step === "new-password") {
    body = `${field("new-password", "New password", passwordInput("new-password", 'autocomplete="new-password" required minlength="8"'), "At least eight characters.")}
      ${submitButton("Set it and sign in")}${backLink}`;
  } else {
    body = `${field("email", "Email", textInput("email", `type="email" autocomplete="email" required value="${email}"`))}
      ${field("password", "Password", passwordInput("password", 'autocomplete="current-password" required'))}
      ${submitButton("Sign in")}
      <button type="button" class="linkbtn" data-signin-step="forgot">Forgot your password?</button>`;
  }
  $("#signin-form").innerHTML = `<form data-signin="${s.step}" novalidate>${banners}${body}</form>`;
  const first = $("#signin-form input");
  if (first && !(s.step === "password" && s.email)) first.focus();
  else if (first) $("#password").focus();
}

async function afterAttempt(res) {
  signin.resource = res;
  if (res.status === "complete") {
    await clerk.setActive({ session: res.createdSessionId });
    signin.step = "password";
    signin.error = signin.notice = null;
    return route();
  }
  if (res.status === "needs_new_password") {
    signin.step = "new-password";
    return renderSignIn();
  }
  // Two statuses, one mechanism (as serp's email-form.tsx): needs_second_factor
  // is MFA on the account; needs_client_trust is Clerk's Device Trust, a browser
  // that has never signed in before, which every new phone is. Both are a code.
  if (res.status === "needs_second_factor" || res.status === "needs_client_trust") {
    const factors = res.supportedSecondFactors || [];
    const chosen = ["totp", "email_code", "phone_code", "backup_code"].find((k) => factors.some((f) => f.strategy === k));
    if (!chosen) throw new Error("This account needs a second step this page cannot do. Sign in to the retail app once, then try again.");
    signin.factor = chosen;
    const f = factors.find((x) => x.strategy === chosen);
    if (chosen === "email_code") {
      await res.prepareSecondFactor({ strategy: "email_code", emailAddressId: f.emailAddressId });
      signin.notice = `A six-digit code is on its way to ${signin.email.trim()}.`;
    } else if (chosen === "phone_code") {
      await res.prepareSecondFactor({ strategy: "phone_code", phoneNumberId: f.phoneNumberId });
      signin.notice = "A six-digit code has been texted to you.";
    }
    signin.step = "second-factor";
    return renderSignIn();
  }
  throw new Error(`Sign-in stopped at "${res.status}", which this screen does not handle yet.`);
}

async function submitSignIn(form) {
  const s = signin;
  const button = $("button[type=submit]", form);
  button.disabled = true;
  button.insertAdjacentHTML("afterbegin", SPINNER);
  s.error = null;
  try {
    if (s.step === "password") {
      s.email = $("#email").value;
      await afterAttempt(await clerk.client.signIn.create({ identifier: s.email.trim(), password: $("#password").value }));
    } else if (s.step === "second-factor") {
      await afterAttempt(await s.resource.attemptSecondFactor({ strategy: s.factor, code: $("#second-factor").value.trim() }));
    } else if (s.step === "forgot") {
      s.email = $("#reset-email").value;
      s.resource = await clerk.client.signIn.create({ strategy: "reset_password_email_code", identifier: s.email.trim() });
      s.notice = `A six-digit code is on its way to ${s.email.trim()}.`;
      s.step = "code";
      renderSignIn();
    } else if (s.step === "code") {
      await afterAttempt(await s.resource.attemptFirstFactor({ strategy: "reset_password_email_code", code: $("#reset-code").value.trim() }));
    } else if (s.step === "new-password") {
      await afterAttempt(await s.resource.resetPassword({ password: $("#new-password").value, signOutOfOtherSessions: true }));
    }
  } catch (e) {
    const code = (e && e.errors && e.errors[0] && e.errors[0].code) || "";
    if (code === "session_exists" || code.includes("already_signed_in")) return location.reload();
    s.error = e && e.errors ? describeClerkError(e) : e.message || "Sign-in was refused.";
    renderSignIn();
  }
}

document.addEventListener("submit", (ev) => {
  const form = ev.target.closest("form[data-signin]");
  if (!form) return;
  ev.preventDefault();
  submitSignIn(form);
});

async function api(path, opts = {}) {
  const token = await clerk.session.getToken();
  const r = await fetch(path, {
    ...opts,
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json", ...(opts.headers || {}) },
  });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(body.detail || `The server answered ${r.status}. Try again.`), { status: r.status });
  return body;
}

// -- a person's number, and opening the chat in WhatsApp -----------------------------------

// Pakistani mobiles read as +92 300 1234567, UK as +44 7398 090615; anything
// else as + and its digits.
function formatPhone(phone) {
  const d = String(phone || "").replace(/\D/g, "");
  if (!d) return "";
  if (d.startsWith("92") && d.length === 12) return `+92 ${d.slice(2, 5)} ${d.slice(5)}`;
  if (d.startsWith("44") && d.length === 12) return `+44 ${d.slice(2, 6)} ${d.slice(6)}`;
  return `+${d}`;
}

function who(c) {
  return c.name || formatPhone(c.phone) || (c.channel === "instagram" ? "Instagram customer" : "Customer");
}

function avatarFor(c) {
  return /\p{L}/u.test(c.name || "") ? initials(c.name) : icon("user", "s16");
}

// WhatsApp has no link to one message, only to a chat. On Android this opens
// the chat in WhatsApp Business (the app the shop's number lives in), and falls
// back to wa.me, which asks which WhatsApp to use.
function chatHref(c) {
  if (c.channel === "instagram") return "https://www.instagram.com/direct/inbox/";
  const d = String(c.phone || "").replace(/\D/g, "");
  if (!d) return null;
  const web = `https://wa.me/${d}`;
  return /Android/i.test(navigator.userAgent)
    ? `intent://send?phone=${d}#Intent;scheme=whatsapp;package=com.whatsapp.w4b;S.browser_fallback_url=${encodeURIComponent(web)};end`
    : web;
}

function openLink(c, cls) {
  const href = chatHref(c);
  if (!href) return "";
  const where = c.channel === "instagram" ? "Open Instagram" : "Open in WhatsApp";
  const target = href.startsWith("intent:") ? "" : ' target="_blank" rel="noopener"';
  return `<a class="${cls}" href="${esc(href)}"${target} data-opened="${c.id ?? c.conversation_id}">${icon("external", "s16")}${where}</a>`;
}

// -- serp's dialog: a sheet on the bottom edge of a phone, centred on a wide screen ---------

function ask({ title, text = "", confirm = "Confirm", cancel = "Cancel", tone = "action" }) {
  return new Promise((resolve) => {
    const before = document.activeElement;
    const root = document.createElement("div");
    root.className = "overlay";
    root.innerHTML = `<div class="scrim" data-close></div>
      <div class="dialogwrap"><div class="dialog" role="dialog" aria-modal="true" aria-labelledby="dialog-title" tabindex="-1">
        <div class="dhead"><h2 id="dialog-title">${esc(title)}</h2>
          <button class="btn ghost icon sm" data-close aria-label="Close">${icon("close")}</button></div>
        ${text ? `<div class="dbody"><p>${esc(text)}</p></div>` : ""}
        <div class="dfoot"><button class="btn ghost" data-close>${esc(cancel)}</button>
          <button class="btn ${tone}" data-ok>${esc(confirm)}</button></div>
      </div></div>`;
    const finish = (answer) => {
      document.removeEventListener("keydown", onKey, true);
      root.remove();
      if (before && before.focus) before.focus();
      resolve(answer);
    };
    const onKey = (e) => {
      if (e.key === "Escape") { e.stopPropagation(); finish(false); return; }
      if (e.key !== "Tab") return;
      const f = [...root.querySelectorAll("button")];
      const i = f.indexOf(document.activeElement);
      if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && i === f.length - 1) { e.preventDefault(); f[0].focus(); }
    };
    root.addEventListener("click", (e) => {
      if (e.target.closest("[data-ok]")) finish(true);
      else if (e.target.closest("[data-close]")) finish(false);
    });
    document.addEventListener("keydown", onKey, true);
    document.body.appendChild(root);
    requestAnimationFrame(() => $("[data-ok]", root).focus());
  });
}

// -- the alarm while the app is open ----------------------------------------------------------
//
// Notifications ring the phone when the app is closed. While it is open and on
// screen, the page rings itself: a chime when a chat goes over the alert time
// and again at each repeat, and a loud alarm with vibration once a chat has
// waited past the loud time. It stops when somebody taps On it. A browser only
// lets a page make sound after a tap, so until then a banner asks for one.

const alarm = {
  ctx: null,
  known: new Set(),
  lastChime: 0,
  lastLoud: 0,
  on() {
    try { return localStorage.getItem("chats-sound") !== "off"; } catch (e) { return true; }
  },
  set(on) {
    try { localStorage.setItem("chats-sound", on ? "on" : "off"); } catch (e) {}
  },
  unlock() {
    if (!this.ctx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (AC) this.ctx = new AC();
    }
    if (this.ctx && this.ctx.state === "suspended") this.ctx.resume().then(() => latest && renderAlarm(latest));
  },
  ready() {
    return this.on() && this.ctx && this.ctx.state === "running";
  },
  tone(freq, at, length, gain) {
    const o = this.ctx.createOscillator();
    const g = this.ctx.createGain();
    o.type = "triangle";
    o.frequency.value = freq;
    g.gain.setValueAtTime(0.0001, at);
    g.gain.exponentialRampToValueAtTime(gain, at + 0.02);
    g.gain.exponentialRampToValueAtTime(0.0001, at + length);
    o.connect(g).connect(this.ctx.destination);
    o.start(at);
    o.stop(at + length + 0.05);
  },
  chime() {
    if (!this.ready()) return;
    const t = this.ctx.currentTime;
    this.tone(880, t, 0.3, 0.3);
    this.tone(1175, t + 0.2, 0.45, 0.3);
    if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
  },
  loud() {
    if (!this.ready()) return;
    const t = this.ctx.currentTime;
    for (let i = 0; i < 8; i++) this.tone(i % 2 ? 700 : 1050, t + i * 0.32, 0.3, 0.9);
    if (navigator.vibrate) navigator.vibrate([600, 200, 600, 200, 600, 200, 1200]);
  },
  check(d) {
    const th = d.thresholds;
    const need = d.waiting.filter((w) => w.breached && !w.acked_by);
    const loud = th.loud_after_seconds ? need.filter((w) => w.business_waited_seconds >= th.loud_after_seconds) : [];
    const fresh = need.some((w) => !this.known.has(w.conversation_id));
    this.known = new Set(need.map((w) => w.conversation_id));
    const now = Date.now();
    if (loud.length && now - this.lastLoud >= 30e3) {
      this.lastLoud = now;
      this.loud();
    } else if (need.length && (fresh || (th.repeat_every_seconds && now - this.lastChime >= th.repeat_every_seconds * 1000))) {
      this.lastChime = now;
      this.chime();
    }
  },
};

document.addEventListener("pointerdown", () => alarm.unlock(), { passive: true });

// -- routing ------------------------------------------------------------------------------------

let latest = null; // the last /api/summary
let openChat = null; // the chat on screen
let chatPushed = false; // whether opening it added a history entry
let chatSig = "";

async function route() {
  if (!clerk.user) {
    $("#tabs").hidden = true;
    $("#tools").hidden = true;
    show("signin");
    renderSignIn();
    return;
  }
  me = await api("/api/me");
  const name = me.display_name || clerk.user.fullName || "";
  $("#avatar").innerHTML = initials(name);
  $("#tools").hidden = false;
  if (me.status !== "active") {
    $("#tabs").hidden = true;
    $("#title").textContent = "Chats";
    $("#pending-id").textContent = me.clerk_user_id;
    if (!$("#pending-name").value) $("#pending-name").value = name;
    show("pending");
    clearTimeout(timer);
    timer = setTimeout(route, 20000);
    return;
  }
  $("#tabs").hidden = false;
  for (const b of document.querySelectorAll("[data-manager]")) b.hidden = me.role !== "manager";
  openTab(tab);
  const c = Number(new URLSearchParams(location.search).get("c"));
  if (c) showChat(c, { push: false });
  poll();
}

const TITLES = { waiting: "Waiting", stats: "Numbers", team: "Team", settings: "Settings" };

function openTab(name) {
  tab = name;
  $("#title").textContent = TITLES[name];
  for (const b of document.querySelectorAll("#tabs button")) {
    b.classList.toggle("on", b.dataset.tab === name);
    b.setAttribute("aria-current", b.dataset.tab === name ? "page" : "false");
  }
  show(name);
  window.scrollTo(0, 0);
  if (name === "team") return loadTeam();
  if (name === "settings") return renderSettings();
  if (name === "stats") return loadNumbers();
  if (latest) renderWaiting(latest);
}

// The Waiting list, the alarm and an open chat stay current every 15 seconds
// while the app is on screen.
async function poll() {
  clearTimeout(timer);
  if (!me || me.status !== "active") return;
  try {
    latest = await api("/api/summary?days=1");
    if (tab === "waiting") renderWaiting(latest);
    renderAlarm(latest);
    alarm.check(latest);
    if (openChat) loadChat(openChat, true);
  } catch (e) {
    if (e.status === 403) return route();
    toast(e.message, "bad");
  }
  if (document.visibilityState === "visible") timer = setTimeout(poll, 15000);
}

// -- waiting --------------------------------------------------------------------------------------

function chatCard(w, d, quiet = false) {
  const id = w.conversation_id;
  const late = w.breached && !quiet && !w.acked_by;
  const badges = [];
  if (w.acked_by && !quiet) badges.push(`<span class="badge good">${icon("hand", "s12")}${esc(w.acked_by)} is on it</span>`);
  else if (late) badges.push(`<span class="badge bad">Over ${dur(d.thresholds.staff_seconds)}</span>`);
  if (w.alerted.includes("manager") && !quiet) badges.push('<span class="badge warn">Manager alerted</span>');
  const sub = [
    w.name && w.phone ? `<span data-numeric>${esc(formatPhone(w.phone))}</span>` : "",
    `<span>${esc(CHANNEL[w.channel] || w.channel)}</span>`,
  ].join("");
  const closed = w.wall_waited_seconds - w.business_waited_seconds > 60 ? `<span>${dur(w.wall_waited_seconds)} including closed hours</span>` : "";
  const many = w.unanswered > 1 ? `<span>${plural(w.unanswered, "message")}</span>` : "";
  const take = !quiet && !w.acked_by ? `<button class="btn sm action" data-ack="${id}">${icon("hand", "s16")}On it</button>` : "";
  return `<article class="card chat${late ? " late rail" : ""}" id="c${id}" data-open="${id}">
    <div class="top">
      <span class="avatar md" aria-hidden="true">${avatarFor(w)}</span>
      <div class="who"><div class="name">${esc(who(w))}</div><div class="sub">${sub}</div></div>
      <div class="waited"><strong data-numeric>${dur(w.business_waited_seconds)}</strong><span class="meta muted">waiting</span></div>
    </div>
    <div class="preview"><span class="text">${w.preview ? esc(w.preview) : "Show the chat"}</span>${icon("next", "s16")}</div>
    <div class="facts"><span>Since ${clock(w.waiting_since, quiet)}</span>${many}${closed}${badges.join("")}</div>
    <div class="actions">${take}${openLink(w, "btn sm")}</div>
  </article>`;
}

function renderAlarm(d) {
  const need = d.waiting.filter((w) => w.breached && !w.acked_by);
  const el = $("#alarm");
  if (!need.length) { el.hidden = true; return; }
  const th = d.thresholds;
  const loud = th.loud_after_seconds && need.some((w) => w.business_waited_seconds >= th.loud_after_seconds);
  const sound = !alarm.on() ? "" : alarm.ready() ? "" : '<span class="hint">Tap anywhere so this phone can sound the alarm.</span>';
  el.className = `banner bad rail alarm${loud ? " loud" : ""}`;
  el.innerHTML = `${icon("bell")}<div class="text"><b>${need.length === 1 ? `${esc(who(need[0]))} needs somebody` : `${need.length} chats need somebody`}</b>
    Tap On it to stop the alerts, or open the chat in WhatsApp and reply.${sound}</div>`;
  el.hidden = false;
}

function renderWaiting(d) {
  const banners = [];
  for (const e of d.health.urgent_events) {
    if (Date.now() - new Date(e.received_at) > 7 * 864e5) continue;
    banners.push(banner("bad", "WhatsApp disconnected", `Missed chats are not being detected since ${clock(e.received_at, true)}. Reconnect the number in YCloud.`));
  }
  if (d.health.setup_missing && d.health.setup_missing.length) {
    banners.push(banner("bad", "Server setup is incomplete",
      `Set ${d.health.setup_missing.map((n) => `<span class="mono">${esc(n)}</span>`).join(", ")} in Vercel's environment variables, then redeploy.`));
  }
  if (!d.health.tick || Date.now() - new Date(d.health.tick) > 180e3) {
    banners.push(banner("bad", "Alerts have stopped", "The alert clock has not run for over 3 minutes, so nobody is being alerted."));
  }
  $("#banners").innerHTML = banners.join("");

  $("#waiting-list").innerHTML = d.waiting.length
    ? d.waiting.map((w) => chatCard(w, d)).join("")
    : `<div class="card"><div class="empty"><div class="tile">${icon("checkCircle")}</div>
        <div class="title">Nobody is waiting</div><div class="line">New chats appear here as they arrive.</div></div></div>`;
  const gu = $("#given-up");
  gu.hidden = !d.given_up.length;
  if (d.given_up.length) {
    $("summary", gu).textContent = `${plural(d.given_up.length, "older unanswered chat")}, no longer alerted`;
    $(".list", gu).innerHTML = d.given_up.map((w) => chatCard(w, d, true)).join("");
  }
  const th = d.thresholds;
  const repeat = th.repeat_every_seconds ? `, again every ${dur(th.repeat_every_seconds)} until somebody is on it` : "";
  const loud = th.loud_after_seconds ? `, loudly from ${dur(th.loud_after_seconds)}` : "";
  $("#updated").textContent = `Updated ${new Date(d.generated_at).toLocaleTimeString("en-GB", { timeZone: TZ, hourCycle: "h23" })}. Staff are alerted at ${dur(th.staff_seconds)}${repeat}${loud}. Managers at ${dur(th.manager_seconds)}. Open hours only.`;
  updateNudge();
  window.RepliesMore?.waiting(d);
}

function banner(tone, title, text) {
  return `<div class="banner ${tone}">${icon("info")}<div class="text"><b>${esc(title)}</b>${text}</div></div>`;
}

async function takeChat(id, quiet = false) {
  await api(`/api/conversations/${id}/ack`, { method: "POST", keepalive: true });
  if (!quiet) toast("You are on it. The alerts for this chat have stopped.", "good");
  poll();
}

// -- one chat -----------------------------------------------------------------------------------------

const KINDS = {
  audio: ["Voice note", "play", "listen to"],
  image: ["Photo", "gallery", "see"],
  sticker: ["Sticker", "gallery", "see"],
  video: ["Video", "play", "watch"],
  document: ["Document", "file", "open"],
  location: ["Location", "pin", "see"],
  contacts: ["Contact card", "user", "see"],
  order: ["Cart order", "file", "see"],
  media_placeholder: ["A picture or file", "gallery", "see"],
  unsupported: ["A message this app cannot show", "info", "see"],
};
const HIDDEN_TYPES = new Set(["system", "request_welcome", "ephemeral", "seen", "edit"]);
const mediaUrls = new Map();

function showChat(id, { push = true } = {}) {
  openChat = id;
  chatSig = "";
  chatPushed = push;
  if (push) history.pushState({ chat: id }, "", `/?c=${id}`);
  $("#chat-thread").innerHTML = `<div class="centre">${SPINNER}</div>`;
  for (const s of ["#chat-status", "#chat-foot", "#chat-sub"]) $(s).innerHTML = "";
  $("#chat-name").textContent = "";
  $("#chat-avatar").innerHTML = "";
  $("#chatview").hidden = false;
  document.body.classList.add("chat-open");
  loadChat(id);
}

function closeChat(fromHistory = false) {
  if (!openChat) return;
  openChat = null;
  $("#chatview").hidden = true;
  document.body.classList.remove("chat-open");
  for (const u of mediaUrls.values()) URL.revokeObjectURL(u);
  mediaUrls.clear();
  if (!fromHistory) {
    if (chatPushed) history.back();
    else history.replaceState(null, "", "/");
  }
  if (tab === "waiting" && latest) renderWaiting(latest);
}

window.addEventListener("popstate", () => {
  const c = Number(new URLSearchParams(location.search).get("c"));
  if (c && c !== openChat) showChat(c, { push: false });
  else if (!c) closeChat(true);
});

async function loadChat(id, quiet = false) {
  try {
    const d = await api(`/api/conversations/${id}`);
    if (openChat === id) renderChat(d);
  } catch (e) {
    if (quiet || openChat !== id) return;
    $("#chat-thread").innerHTML = `<div class="empty"><div class="tile">${icon("alert")}</div><div class="title">This chat did not open</div><div class="line">${esc(e.message)}</div></div>`;
  }
}

function dayLabel(iso) {
  const key = (t) => new Date(t).toLocaleDateString("en-CA", { timeZone: TZ });
  const day = key(iso);
  if (day === key(Date.now())) return "Today";
  if (day === key(Date.now() - 864e5)) return "Yesterday";
  return new Date(iso).toLocaleDateString("en-GB", { timeZone: TZ, weekday: "short", day: "numeric", month: "short" });
}

function messageHtml(m, c, mediaOk) {
  const by = m.sent_via === "api" ? "AI · " : m.msg_type === "automated" ? "Automatic · " : "";
  const at = `<span class="time" data-numeric>${by}${clock(m.sent_at)}</span>`;
  if (m.msg_type === "dismissed") return `<div class="sys">Marked handled ${clock(m.sent_at)}</div>`;
  if (m.msg_type === "deleted" || m.msg_type === "revoke") return `<div class="sys">A message was deleted</div>`;
  if (m.msg_type === "reaction") return `<div class="sys">${m.direction === "in" ? "The customer" : "The shop"} reacted ${esc(m.text || "")}</div>`;
  if (HIDDEN_TYPES.has(m.msg_type)) return "";
  const side = m.direction === "in" ? "in" : "out";
  let body;
  if (!m.msg_type || ["text", "postback", "button", "interactive", "ai_handover", "automated"].includes(m.msg_type)) {
    body = m.text == null
      ? '<div class="words muted">The text of this message is not kept.</div>'
      : `<div class="words">${esc(m.text)}</div>`;
  } else {
    const [word, ic, verb] = KINDS[m.msg_type] || ["A message", "info", "see"];
    const caption = m.text && !/^\[.*\]$/.test(m.text) ? `<div class="words">${esc(m.text)}</div>` : "";
    if (m.has_media && mediaOk && ["image", "sticker", "audio", "video", "document"].includes(m.msg_type)) {
      body = `<button class="media" data-media="${m.id}" data-kind="${m.msg_type}" data-mime="${esc(m.media_mime || "")}">
          ${icon(ic, "s20")}<span><b>${word}</b><span class="muted">Tap to ${verb === "see" ? "show" : verb === "listen to" ? "play" : verb}</span></span></button>${caption}`;
    } else {
      body = `<div class="media still">${icon(ic, "s20")}<span><b>${word}</b><span class="muted">Open the chat in ${c.channel === "instagram" ? "Instagram" : "WhatsApp"} to ${verb} it.</span></span></div>${caption}`;
    }
  }
  return `<div class="msg ${side}"><div class="bubble">${body}${at}</div></div>`;
}

function renderChat(d) {
  const c = d.conversation;
  const sig = `${d.messages.length}:${d.messages.length ? d.messages[d.messages.length - 1].id : 0}:${c.state}:${c.acked.length}`;
  $("#chat-avatar").innerHTML = avatarFor(c);
  $("#chat-name").textContent = who(c);
  $("#chat-sub").innerHTML = [c.name && c.phone ? `<span data-numeric>${esc(formatPhone(c.phone))}</span>` : "", `<span>${esc(CHANNEL[c.channel] || c.channel)}</span>`].join("");

  const th = latest ? latest.thresholds : { staff_seconds: 120 };
  let status = "";
  if (c.state === "waiting" && c.acked.length) {
    status = `<div class="banner good">${icon("hand")}<div class="text"><b>${esc(c.acked[0].name)} is on it</b>Since ${clock(c.acked[0].acked_at)}. The alerts for this chat have stopped.</div></div>`;
  } else if (c.state === "waiting" && c.business_waited_seconds != null) {
    const late = c.business_waited_seconds >= th.staff_seconds;
    status = `<div class="banner ${late ? "bad" : "info"}">${icon("clock")}<div class="text"><b>Waiting ${dur(c.business_waited_seconds)}</b>${late
      ? "Over the alert time. Alerts repeat until somebody taps On it or replies." : "Counting open hours only."}</div></div>`;
  }
  $("#chat-status").innerHTML = status;

  const foot = [];
  if (c.state === "waiting" && !c.acked.length) foot.push(`<button class="btn action" data-ack="${c.id}">${icon("hand", "s16")}On it</button>`);
  foot.push(openLink(c, "btn solid"));
  if (c.state === "waiting") foot.push(`<button class="btn ghost" data-dismiss="${c.id}">${icon("check", "s16")}Mark handled</button>`);
  $("#chat-foot").innerHTML = foot.join("");
  window.AlertsMore?.chat(c);
  window.RepliesMore?.chat(c);

  if (sig === chatSig) return; // nothing new: leave a playing voice note alone
  const fresh = chatSig === "";
  chatSig = sig;
  const parts = [];
  let lastDay = "";
  for (const m of d.messages) {
    const html = messageHtml(m, c, d.media_available);
    if (!html) continue;
    const day = dayLabel(m.sent_at);
    if (day !== lastDay) { parts.push(`<div class="day"><span>${esc(day)}</span></div>`); lastDay = day; }
    parts.push(html);
  }
  if (d.messages.length >= 300) parts.unshift('<div class="sys">Older messages are not shown here.</div>');
  const thread = $("#chat-thread");
  const atBottom = fresh || thread.scrollHeight - thread.scrollTop - thread.clientHeight < 80;
  thread.innerHTML = parts.join("") || '<div class="sys">No messages stored for this chat.</div>';
  if (atBottom) thread.scrollTop = thread.scrollHeight;
  // Pictures show without a tap, newest first; voice notes, videos and files wait for one.
  const pics = [...thread.querySelectorAll('[data-kind="image"],[data-kind="sticker"]')].reverse().slice(0, 8);
  pics.reduce((p, b) => p.then(() => showMedia(b).catch(() => {})), Promise.resolve());
}

async function mediaUrl(id) {
  if (mediaUrls.has(id)) return mediaUrls.get(id);
  const token = await clerk.session.getToken();
  const r = await fetch(`/api/media/${id}`, { headers: { Authorization: `Bearer ${token}` } });
  if (!r.ok) {
    const b = await r.json().catch(() => ({}));
    throw new Error(b.detail || "This file did not load. Open the chat in WhatsApp to see it.");
  }
  const url = URL.createObjectURL(await r.blob());
  mediaUrls.set(id, url);
  return url;
}

async function showMedia(button) {
  const kind = button.dataset.kind;
  if (button.dataset.loading) return;
  button.dataset.loading = "1";
  button.insertAdjacentHTML("beforeend", SPINNER);
  try {
    const url = await mediaUrl(button.dataset.media);
    let el;
    if (kind === "image" || kind === "sticker") {
      el = Object.assign(document.createElement("img"), { src: url, alt: kind === "image" ? "Photo from the customer" : "Sticker", className: `shot ${kind}` });
    } else if (kind === "audio") {
      el = Object.assign(document.createElement("audio"), { src: url, controls: true, autoplay: true, className: "voice" });
    } else if (kind === "video") {
      el = Object.assign(document.createElement("video"), { src: url, controls: true, autoplay: true, playsInline: true, className: "shot" });
    } else {
      const a = Object.assign(document.createElement("a"), { href: url, target: "_blank", rel: "noopener", className: "media" });
      a.innerHTML = `${icon("file", "s20")}<span><b>Document</b><span class="muted">Opened. Tap to open again.</span></span>`;
      window.open(url, "_blank", "noopener");
      el = a;
    }
    button.replaceWith(el);
  } catch (e) {
    button.querySelector(".spinner")?.remove();
    delete button.dataset.loading;
    button.classList.add("failed");
    const hint = button.querySelector(".muted");
    if (hint) hint.textContent = e.message;
    throw e;
  }
}

// -- numbers --------------------------------------------------------------------------------------------

let numbersDays = 30;
let numbersData = null;

async function loadNumbers() {
  if (!numbersData) $("#numbers-body").innerHTML = `<div class="centre">${SPINNER}</div>`;
  try {
    const [n, s] = await Promise.all([api(`/api/numbers?days=${numbersDays}`), api(`/api/summary?days=${numbersDays}`)]);
    numbersData = { n, s };
    renderNumbers();
  } catch (e) {
    if (e.status === 403) return route();
    toast(e.message, "bad");
  }
}

function figure(label, value, strong = false) {
  return `<div class="figure"><div class="label">${label}</div><div class="value${strong ? " strong" : ""}" data-numeric>${value}</div></div>`;
}

function pct(part, whole) {
  return whole ? `${Math.round((100 * part) / whole)}%` : NONE;
}

function statCard(title, s, th) {
  if (!s || !s.waits) return "";
  const figs = [
    figure("Median first reply", dur(s.median_business), true),
    figure("9 in 10 within", dur(s.p90_business), true),
    figure("Answered", s.answered),
    figure(`Answered after ${dur(th)}`, s.breached_answered),
    figure("Never answered", s.unanswered),
    figure("Came in while closed", s.out_of_hours),
  ];
  return `<div class="card"><div class="head"><h3>${title}</h3><span class="count">${s.waits}</span></div>
    <div class="body figures">${figs.join("")}</div></div>`;
}

// Days, or weeks for 90 days so a bar stays wider than a hairline.
function slotsFor(n) {
  const days = n.daily.map((r) => ({ ...r, missed: Math.max(0, r.waits - r.on_time) }));
  if (n.days < 90) {
    return days.map((r) => {
      const d = new Date(`${r.day}T12:00:00Z`);
      return {
        ...r,
        long: d.toLocaleDateString("en-GB", { timeZone: "UTC", weekday: "short", day: "numeric", month: "short" }),
        short: n.days <= 7 ? d.toLocaleDateString("en-GB", { timeZone: "UTC", weekday: "short" }) : d.toLocaleDateString("en-GB", { timeZone: "UTC", day: "numeric", month: "short" }),
      };
    });
  }
  const weeks = [];
  for (let end = days.length; end > 0; end -= 7) {
    const chunk = days.slice(Math.max(0, end - 7), end);
    const first = new Date(`${chunk[0].day}T12:00:00Z`);
    const label = first.toLocaleDateString("en-GB", { timeZone: "UTC", day: "numeric", month: "short" });
    weeks.unshift({
      waits: chunk.reduce((a, r) => a + r.waits, 0),
      on_time: chunk.reduce((a, r) => a + r.on_time, 0),
      missed: chunk.reduce((a, r) => a + r.missed, 0),
      median: null,
      long: `Week from ${label}`,
      short: label,
    });
  }
  return weeks;
}

function niceMax(v) {
  if (v <= 4) return 4;
  const p = 10 ** Math.floor(Math.log10(v));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}

function barPath(x, y, w, h, round) {
  const r = round ? Math.min(4, w / 2, h) : 0;
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

function drawBars(slots) {
  const box = $("#trend-chart");
  const W = Math.max(280, Math.floor(box.clientWidth));
  const H = 168, left = 30, bottom = 22, top = 8;
  const max = niceMax(Math.max(1, ...slots.map((s) => s.waits)));
  const inner = H - top - bottom;
  const step = (W - left) / slots.length;
  const bw = Math.max(3, Math.min(28, step - 2));
  const y = (v) => top + inner - (v / max) * inner;
  const base = top + inner;
  const every = slots.length <= 7 ? 1 : slots.length <= 14 ? 2 : Math.ceil(slots.length / 5);
  let svg = `<rect class="hover" x="0" y="${top}" width="${step}" height="${inner}" rx="4" visibility="hidden"/>`;
  for (const t of [0, max / 2, max]) {
    svg += `<line class="grid${t ? "" : " base"}" x1="${left}" x2="${W}" y1="${y(t)}" y2="${y(t)}"/><text class="axis" x="${left - 6}" y="${y(t) + 4}" text-anchor="end">${Number.isInteger(t) ? t : t.toFixed(1)}</text>`;
  }
  slots.forEach((s, i) => {
    const x = left + i * step + (step - bw) / 2;
    const hOn = (s.on_time / max) * inner;
    const hMiss = (s.missed / max) * inner;
    if (s.on_time) svg += `<path class="s1" d="${barPath(x, base - hOn, bw, hOn, !s.missed)}"/>`;
    if (s.missed) {
      const gap = s.on_time ? 2 : 0;
      svg += `<path class="s2" d="${barPath(x, base - hOn - hMiss, bw, Math.max(1, hMiss - gap), true)}"/>`;
    }
    if ((slots.length - 1 - i) % every === 0) svg += `<text class="axis" x="${left + i * step + step / 2}" y="${H - 6}" text-anchor="middle">${esc(s.short)}</text>`;
  });
  svg += `<rect class="hit" x="${left}" y="0" width="${W - left}" height="${H}" fill="transparent"/>`;
  const label = `${slots.length} bars of chats per ${numbersData.n.days >= 90 ? "week" : "day"}, answered on time and missed.`;
  box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${label}">${svg}</svg><div class="tip" hidden></div>`;
  const svgEl = $("svg", box), tip = $(".tip", box), hover = $(".hover", box);
  const at = (ev) => {
    const r = svgEl.getBoundingClientRect();
    const i = Math.floor((ev.clientX - r.left - left) / step);
    if (i < 0 || i >= slots.length) { hover.setAttribute("visibility", "hidden"); tip.hidden = true; return; }
    const s = slots[i];
    hover.setAttribute("x", left + i * step);
    hover.setAttribute("visibility", "visible");
    tip.innerHTML = `<b>${esc(s.long)}</b>
      <div class="kvline"><span><i class="sw s1"></i>On time</span><span data-numeric>${s.on_time}</span></div>
      <div class="kvline"><span><i class="sw s2"></i>Missed</span><span data-numeric>${s.missed}</span></div>
      <div class="kvline"><span>All chats</span><span data-numeric>${s.waits}</span></div>
      ${s.median != null ? `<div class="kvline"><span>Median first reply</span><span data-numeric>${dur(s.median)}</span></div>` : ""}`;
    tip.hidden = false;
    const cx = left + i * step + step / 2;
    tip.style.left = `${Math.min(Math.max(cx - tip.offsetWidth / 2, 0), W - tip.offsetWidth)}px`;
  };
  svgEl.addEventListener("pointermove", at);
  svgEl.addEventListener("pointerdown", at);
  svgEl.addEventListener("pointerleave", (ev) => { if (ev.pointerType === "mouse") { tip.hidden = true; hover.setAttribute("visibility", "hidden"); } });
}

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

function drawHeat(grid) {
  const box = $("#heat-chart");
  const W = Math.max(280, Math.floor(box.clientWidth));
  const left = 34, rowH = 20, bottom = 18;
  const H = rowH * 7 + bottom;
  const cell = (W - left) / 24;
  const max = Math.max(1, ...grid.flat());
  let svg = "";
  grid.forEach((row, r) => {
    svg += `<text class="axis" x="0" y="${r * rowH + 14}">${WEEKDAYS[r].slice(0, 3)}</text>`;
    row.forEach((v, h) => {
      const level = v ? Math.min(4, Math.ceil(4 * Math.sqrt(v / max))) : 0;
      svg += `<rect class="h${level}" x="${left + h * cell + 1}" y="${r * rowH + 1}" width="${Math.max(1, cell - 2)}" height="${rowH - 2}" rx="2" data-r="${r}" data-h="${h}"/>`;
    });
  });
  for (const h of [0, 6, 12, 18]) svg += `<text class="axis" x="${left + h * cell + 1}" y="${H - 4}">${String(h).padStart(2, "0")}:00</text>`;
  box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="Chats by weekday and hour">${svg}</svg><div class="tip" hidden></div>`;
  const svgEl = $("svg", box), tip = $(".tip", box);
  const at = (ev) => {
    const rect = ev.target.closest("rect[data-r]");
    for (const x of box.querySelectorAll("rect.on")) x.classList.remove("on");
    if (!rect) { tip.hidden = true; return; }
    rect.classList.add("on");
    const r = Number(rect.dataset.r), h = Number(rect.dataset.h);
    const v = grid[r][h];
    tip.innerHTML = `<b>${WEEKDAYS[r]}, ${String(h).padStart(2, "0")}:00 to ${String((h + 1) % 24).padStart(2, "0")}:00</b><div>${plural(v, "chat")}</div>`;
    tip.hidden = false;
    const cx = left + h * cell + cell / 2;
    tip.style.left = `${Math.min(Math.max(cx - tip.offsetWidth / 2, 0), W - tip.offsetWidth)}px`;
    tip.style.top = `${Math.max(0, r * rowH - tip.offsetHeight - 6)}px`;
  };
  svgEl.addEventListener("pointermove", at);
  svgEl.addEventListener("pointerdown", at);
  svgEl.addEventListener("pointerleave", (ev) => { if (ev.pointerType === "mouse") { tip.hidden = true; for (const x of box.querySelectorAll("rect.on")) x.classList.remove("on"); } });
}

function renderNumbers() {
  const { n, s } = numbersData;
  const th = n.staff_seconds;
  $("#range").innerHTML = [7, 30, 90].map((d) => `<button class="btn sm${d === n.days ? " on" : ""}" data-days="${d}">${d} days</button>`).join("");
  const t = n.today;
  const slots = slotsFor(n);
  const onTime = slots.reduce((a, x) => a + x.on_time, 0);
  const missed = slots.reduce((a, x) => a + x.missed, 0);
  const unit = n.days >= 90 ? "week" : "day";
  const rows = slots.map((x) => `<tr><td>${esc(x.long)}</td><td class="num">${x.waits}</td><td class="num">${x.on_time}</td><td class="num">${x.missed}</td><td class="num">${dur(x.median)}</td></tr>`).join("");
  const b = n.before, r = n.recent;
  const compare = (label, before, after) => `<tr><td>${label}</td><td class="num">${before}</td><td class="num">${after}</td></tr>`;
  const stat = [["all", "All chats"], ["whatsapp", "WhatsApp"], ["instagram", "Instagram"]]
    .filter(([k]) => s.response_times[k] && s.response_times[k].waits)
    .map(([k, name]) => statCard(name, s.response_times[k], th)).join("");
  const h = s.health;
  const kv = (k, v) => `<div class="kv"><dt>${k}</dt><dd data-numeric>${v}</dd></div>`;

  $("#numbers-body").innerHTML = `
    <div class="card"><div class="head"><h3>Today</h3></div><div class="body figures four">
      ${figure("Waiting now", t.waiting_now, true)}${figure("Chats", t.waits, true)}
      ${figure("Median first reply", dur(t.median))}${figure("Missed", t.missed)}</div>
      <div class="foot meta muted">Missed means answered after ${dur(th)}, or not answered. Open hours only.</div></div>

    <div class="card"><div class="head"><h3>Per ${unit}</h3>
        <button class="btn sm ghost" data-toggle="trend-table" aria-expanded="false">Show as table</button></div>
      <div class="body">
        <div class="legend"><span><i class="sw s1"></i>Answered within ${dur(th)} <b data-numeric>${onTime}</b></span>
          <span><i class="sw s2"></i>Missed <b data-numeric>${missed}</b></span></div>
        <div class="chart" id="trend-chart"></div>
        <p class="meta muted chart-note">${slots.some((x) => x.waits) ? "Tap a bar for its numbers." : "No chats in this period yet."}</p>
      </div>
      <div class="scroll" id="trend-table" hidden><table><thead><tr><th>${unit === "week" ? "Week" : "Day"}</th><th class="num">Chats</th><th class="num">On time</th><th class="num">Missed</th><th class="num">Median</th></tr></thead><tbody>${rows}</tbody></table></div>
    </div>

    <div class="card"><div class="head"><h3>When chats arrive</h3><span class="meta muted">Last ${n.days + 60} days</span></div>
      <div class="body">
        <div class="chart" id="heat-chart"></div>
        <div class="legend scale"><span>Fewer</span>${[0, 1, 2, 3, 4].map((l) => `<i class="sw h${l}"></i>`).join("")}<span>More</span></div>
      </div></div>

    <div class="card"><div class="head"><h3>Before and after</h3></div>
      ${b.waits ? `<div class="scroll"><table class="compare"><thead><tr><th></th><th class="num">Before</th><th class="num">Last ${n.days} days</th></tr></thead><tbody>
        ${compare("Median first reply", dur(b.median), dur(r.median))}
        ${compare("9 in 10 answered within", dur(b.p90), dur(r.p90))}
        ${compare("Missed", pct(b.missed, b.waits), pct(r.missed, r.waits))}
        ${compare("Chats", b.waits, r.waits)}</tbody></table></div>
        <div class="foot meta muted">Before is the chat history WhatsApp sent when the number was connected. Open hours only.</div>`
      : `<div class="body muted">${h.history_progress != null ? `The chat history is ${esc(h.history_progress)}% received.` : "The chat history arrives once WhatsApp is connected."}</div>`}
    </div>

    ${stat ? `<h2 class="section">By inbox, last ${n.days} days</h2>${stat}` : ""}

    <div class="card"><div class="head"><h3>Connection</h3></div>
      <dl class="body" style="margin:0">${kv("Last WhatsApp message", clock(h.last_whatsapp, true))}${kv("Last Instagram message", clock(h.last_instagram, true))}
        ${kv("Alert clock last ran", clock(h.tick, true))}${kv("Waiting to be processed", h.pending)}${kv("Failed to process", h.failed)}
        ${kv("History messages", h.history_messages)}</dl></div>`;
  drawBars(slots);
  drawHeat(n.heatmap);
}

let resizeTimer = null;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => { if (tab === "stats" && numbersData) { drawBars(slotsFor(numbersData.n)); drawHeat(numbersData.n.heatmap); } }, 150);
});

// -- team (managers) --------------------------------------------------------------------------------------

async function loadTeam() {
  try {
    const d = await api("/api/team");
    $("#team-list").innerHTML = d.members.map((m) => {
      const self = m.clerk_user_id === d.me;
      const id = esc(m.clerk_user_id);
      const name = esc(m.display_name || "");
      const badges = [`<span class="badge${m.role === "manager" ? " deep" : ""}">${m.role === "manager" ? "Manager" : "Staff"}</span>`];
      if (m.status === "pending") badges.push('<span class="badge warn">Waiting for approval</span>');
      const actions = m.status === "pending"
        ? `<button class="btn sm action" data-team="${id}" data-action="approve-staff">Approve</button>
           <button class="btn sm" data-team="${id}" data-action="approve-manager">Approve as manager</button>
           <button class="btn sm ghost" data-team="${id}" data-action="remove" data-name="${name}">Reject</button>`
        : self ? ""
        : `<button class="btn sm" data-team="${id}" data-action="${m.role === "manager" ? "approve-staff" : "approve-manager"}">Make ${m.role === "manager" ? "staff" : "manager"}</button>
           <button class="btn sm ghost" data-team="${id}" data-action="remove" data-name="${name}">Remove</button>`;
      return `<div class="card"><div class="body list" style="gap:12px">
        <div class="row" style="gap:12px;flex-wrap:nowrap"><span class="avatar md" aria-hidden="true">${initials(m.display_name)}</span>
          <div style="flex:1;min-width:0"><div style="font-weight:600">${m.display_name ? name : NONE}${self ? ' <span class="muted small">(you)</span>' : ""}</div>
          <div class="row" style="gap:6px">${badges.join("")}<span class="small muted">${plural(Number(m.devices), "phone")} with alerts</span></div></div></div>
        ${actions ? `<div class="row">${actions}</div>` : ""}</div></div>`;
    }).join("") || `<div class="card"><div class="empty"><div class="tile">${icon("team")}</div><div class="title">Nobody yet</div>
      <div class="line">Staff appear here after they first sign in.</div></div></div>`;
    window.AlertsMore?.team();
  } catch (e) {
    toast(e.message, "bad");
  }
}

// -- notifications ----------------------------------------------------------------------------------------

const isIOS = () => /iPhone|iPad|iPod/.test(navigator.userAgent);
const standalone = () => matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;

function keyBytes(b64) {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from([...raw].map((c) => c.charCodeAt(0)));
}

async function currentSubscription() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) return null;
  const reg = await navigator.serviceWorker.ready;
  return reg.pushManager.getSubscription();
}

async function pushOn() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    $("#ios-hint").hidden = !isIOS();
    return toast(isIOS() ? "Add Chats to the Home Screen first, then open it from there." : "This browser cannot show alerts. Use Chrome on Android.", "bad");
  }
  if (!C.vapidPublicKey) return toast("The server has no push key yet. Set VAPID_PUBLIC_KEY in Vercel.", "bad");
  const permission = await Notification.requestPermission();
  if (permission !== "granted") return toast("Notifications are blocked for this site. Allow them in the phone's settings, then try again.", "bad");
  const reg = await navigator.serviceWorker.ready;
  let sub = await reg.pushManager.getSubscription();
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(C.vapidPublicKey) });
  await api("/api/push/subscribe", { method: "POST", body: JSON.stringify(sub.toJSON()) });
  toast("Alerts turned on for this phone", "good");
  renderSettings();
  updateNudge();
}

async function pushOff() {
  const sub = await currentSubscription();
  if (sub) {
    await api("/api/push/unsubscribe", { method: "POST", body: JSON.stringify({ endpoint: sub.endpoint }) }).catch(() => {});
    await sub.unsubscribe();
  }
}

async function updateNudge() {
  const sub = await currentSubscription().catch(() => null);
  const blocked = "Notification" in window && Notification.permission === "denied";
  $("#nudge").hidden = !!sub || blocked;
}

// -- settings -----------------------------------------------------------------------------------------------

const DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
let shop = null; // { values, can_edit, timezone }
let draftHolidays = [];

function expandDays(token) {
  const out = [];
  for (const part of token.toLowerCase().split(",").map((p) => p.trim()).filter(Boolean)) {
    const [a, b] = part.split("-").map((p) => p.trim());
    let i = DAY_KEYS.indexOf(a);
    const j = b ? DAY_KEYS.indexOf(b) : i;
    if (i < 0 || j < 0) return null;
    for (;;) { out.push(i); if (i === j) break; i = (i + 1) % 7; }
  }
  return out;
}

const hhmm = (t) => t.replace(/^(\d):/, "0$1:").replace(/^24:00$/, "00:00");

// "mon-sat 10:00-22:00; sun 13:00-21:00" as one row a day, or null when the
// hours are split (10:00-13:00,14:30-22:00) and only the text form can say so.
function parseHours(spec) {
  const days = DAY_KEYS.map(() => ({ open: false, from: "10:00", to: "22:00" }));
  for (const part of String(spec || "").split(";").map((p) => p.trim()).filter(Boolean)) {
    const m = part.match(/^([a-z,\- ]+?)\s+(\d{1,2}:\d{2})-(\d{1,2}:\d{2})$/i);
    const list = m && expandDays(m[1]);
    if (!list) return null;
    for (const i of list) {
      if (days[i].open) return null;
      days[i] = { open: true, from: hhmm(m[2]), to: hhmm(m[3]) };
    }
  }
  return days;
}

function buildHours(days) {
  const parts = [];
  let i = 0;
  while (i < 7) {
    if (!days[i].open) { i++; continue; }
    let j = i;
    while (j + 1 < 7 && days[j + 1].open && days[j + 1].from === days[i].from && days[j + 1].to === days[i].to) j++;
    parts.push(`${DAY_KEYS[i]}${j > i ? `-${DAY_KEYS[j]}` : ""} ${days[i].from}-${days[i].to}`);
    i = j + 1;
  }
  return parts.join("; ");
}

const minutes = (sec) => +(sec / 60).toFixed(1);

function numberSetting(id, label, hint, value, unit, edit, step = "0.5") {
  return `<div class="setting"><div class="what"><label for="${id}">${label}</label>${hint ? `<p class="hint">${hint}</p>` : ""}</div>
    <div class="how"><input class="input num" id="${id}" type="number" inputmode="decimal" min="0" step="${step}" value="${value}"${edit ? "" : " disabled"}><span class="unit">${unit}</span></div></div>`;
}

function switchSetting(id, label, hint, on, edit) {
  return `<div class="setting"><div class="what"><label for="${id}">${label}</label>${hint ? `<p class="hint">${hint}</p>` : ""}</div>
    <div class="how"><input type="checkbox" role="switch" class="switch" id="${id}"${on ? " checked" : ""}${edit ? "" : " disabled"}></div></div>`;
}

function holidayList(edit) {
  if (!draftHolidays.length) return `<p class="muted small" style="margin:0">No holidays set.</p>`;
  return `<ul class="chips">${draftHolidays.map((d) => {
    const label = new Date(`${d}T12:00:00Z`).toLocaleDateString("en-GB", { timeZone: "UTC", weekday: "short", day: "numeric", month: "short", year: "numeric" });
    return `<li class="chip">${esc(label)}${edit ? `<button class="x" data-holiday-remove="${esc(d)}" aria-label="Remove ${esc(label)}">${icon("close", "s16")}</button>` : ""}</li>`;
  }).join("")}</ul>`;
}

function renderShop() {
  const v = shop.values;
  const edit = shop.can_edit;
  const days = parseHours(v.business_hours_spec);
  draftHolidays = String(v.closed_dates || "").split(/[,;]/).map((x) => x.trim()).filter(Boolean).sort();
  const hours = days
    ? `<div class="hours">${days.map((d, i) => `<div class="day-row" data-day="${i}">
        <label class="open"><input type="checkbox" class="switch" data-day-open${d.open ? " checked" : ""}${edit ? "" : " disabled"} aria-label="Open on ${WEEKDAYS[i]}"><span aria-hidden="true">${WEEKDAYS[i].slice(0, 3)}</span></label>
        <span class="times"${d.open ? "" : " hidden"}><input class="input" type="time" data-day-from value="${d.from}"${edit ? "" : " disabled"} aria-label="${WEEKDAYS[i]} opens">
          <span class="muted">to</span><input class="input" type="time" data-day-to value="${d.to}"${edit ? "" : " disabled"} aria-label="${WEEKDAYS[i]} closes"></span>
        <span class="muted closed"${d.open ? " hidden" : ""}>Closed</span></div>`).join("")}</div>
       <p class="hint">A closing time before the opening time runs past midnight.</p>`
    : `<div class="field"><label for="set-hours-text">Opening hours</label><input class="input mono" id="set-hours-text" value="${esc(v.business_hours_spec)}"${edit ? "" : " disabled"}>
       <p class="hint">Split hours are written out, for example: mon-thu 10:00-22:00; fri 10:00-13:00,14:30-22:00</p></div>`;

  $("#shop-settings").innerHTML = `
    <div class="card"><div class="head"><h3>Alerts</h3>${edit ? "" : '<span class="meta muted">Managers change these</span>'}</div>
      <div class="body settings">
        ${numberSetting("set-staff", "Alert staff when a chat waits", "Counting open hours only.", minutes(v.sla_staff_seconds), "min", edit)}
        ${numberSetting("set-repeat", "Ring again every", "Until somebody taps On it or replies. 0 rings once.", minutes(v.repeat_every_seconds), "min", edit)}
        ${numberSetting("set-loud", "Make it loud after", "Long vibration, stays on screen. 0 never.", minutes(v.loud_after_seconds), "min", edit)}
        ${numberSetting("set-manager", "Alert managers after", "Once, unless somebody is on it.", minutes(v.sla_manager_seconds), "min", edit)}
        ${switchSetting("set-text", "Show the message in alerts", "Off shows only who is waiting and for how long.", v.notify_with_text, edit)}
        ${numberSetting("set-stale", "Stop alerting about a chat after", "It moves to older unanswered chats.", v.stale_after_hours, "hours", edit, "1")}
        ${numberSetting("set-silence", "Warn managers when nothing arrives for", "In open hours. Usually means WhatsApp is disconnected. 0 never.", v.silence_alert_hours, "hours", edit, "0.5")}
      </div></div>

    <div class="card"><div class="head"><h3>Opening hours</h3><span class="meta muted">${esc(shop.timezone)}</span></div>
      <div class="body">${hours}</div></div>

    <div class="card"><div class="head"><h3>Holidays</h3></div>
      <div class="body list">
        <p class="hint" style="margin:0">Closed all day: no alerts, and chats count from the next opening.</p>
        <div id="holidays">${holidayList(edit)}</div>
        ${edit ? `<div class="row"><input class="input" type="date" id="holiday-new" style="width:auto;flex:1" aria-label="Holiday date">
          <button class="btn" data-holiday-add>${icon("plus", "s16")}Add</button></div>` : ""}
      </div></div>

    ${edit ? `<div id="shop-error"></div><div class="row savebar" id="savebar" hidden><button class="btn ghost" data-shop="reset">Undo changes</button>
      <button class="btn action" data-shop="save">Save settings</button></div>` : ""}`;
}

function readShop() {
  const v = shop.values;
  const num = (id) => Number($(`#${id}`).value);
  const changes = {
    sla_staff_seconds: Math.round(num("set-staff") * 60),
    repeat_every_seconds: Math.round(num("set-repeat") * 60),
    loud_after_seconds: Math.round(num("set-loud") * 60),
    sla_manager_seconds: Math.round(num("set-manager") * 60),
    notify_with_text: $("#set-text").checked,
    stale_after_hours: Math.round(num("set-stale")),
    silence_alert_hours: num("set-silence"),
    closed_dates: draftHolidays.join(","),
  };
  if ($("#set-hours-text")) changes.business_hours_spec = $("#set-hours-text").value.trim();
  else {
    changes.business_hours_spec = buildHours([...document.querySelectorAll(".day-row")].map((row) => ({
      open: $("[data-day-open]", row).checked,
      from: $("[data-day-from]", row).value || "10:00",
      to: $("[data-day-to]", row).value || "22:00",
    })));
  }
  return Object.fromEntries(Object.entries(changes).filter(([k, x]) => x !== v[k]));
}

async function saveShop() {
  const changes = readShop();
  $("#shop-error").innerHTML = "";
  if (!Object.keys(changes).length) return toast("Nothing has changed");
  if (changes.business_hours_spec === "") {
    $("#shop-error").innerHTML = `<div class="banner bad rail" role="alert">${icon("alert")}<div class="text">The shop needs to be open at least one day.</div></div>`;
    return;
  }
  try {
    shop = await api("/api/settings", { method: "PUT", body: JSON.stringify(changes) });
    renderShop();
    toast("Settings saved. They apply from the next minute.", "good");
    poll();
  } catch (e) {
    $("#shop-error").innerHTML = `<div class="banner bad rail" role="alert">${icon("alert")}<div class="text">${esc(e.message)}</div></div>`;
  }
}

async function renderSettings() {
  paintChrome();
  if (!me) return;
  const name = me.display_name || clerk.user?.fullName || "";
  $("#me-avatar").innerHTML = initials(name);
  $("#me-name").innerHTML = name ? esc(name) : NONE;
  $("#me-role").innerHTML = me.role === "manager"
    ? '<span class="badge deep">Manager</span> <span class="small muted">Escalations, the opening summary and connection problems</span>'
    : '<span class="badge">Staff</span> <span class="small muted">An alert when a chat waits too long</span>';
  $("#sound").checked = alarm.on();
  const sub = await currentSubscription().catch(() => null);
  const perm = "Notification" in window ? Notification.permission : "unsupported";
  $("#push-state").textContent = sub ? "On for this phone." : perm === "denied" ? "Blocked in the phone's settings for this site." : "Off for this phone.";
  $("#push-on").hidden = !!sub;
  $("#push-off").hidden = !sub;
  $("#push-test").hidden = !sub;
  $("#ios-hint").hidden = !(isIOS() && !standalone());
  try {
    shop = await api("/api/settings");
    renderShop();
  } catch (e) {
    toast(e.message, "bad");
  }
  window.AlertsMore?.settings();
  window.RepliesMore?.settings();
}

// -- events ------------------------------------------------------------------------------------------------------

// The save bar shows only while something differs from what is saved.
function markDirty() {
  const bar = $("#savebar");
  if (bar && shop) bar.hidden = !Object.keys(readShop()).length;
}

document.addEventListener("input", (ev) => {
  if (ev.target.closest("#shop-settings")) markDirty();
});

document.addEventListener("change", (ev) => {
  const t = ev.target;
  if (t.closest("#shop-settings")) setTimeout(markDirty);
  if (t.id === "sound") { alarm.set(t.checked); alarm.unlock(); if (t.checked) alarm.chime(); return; }
  if (t.matches("[data-day-open]")) {
    const row = t.closest(".day-row");
    $(".times", row).hidden = !t.checked;
    $(".closed", row).hidden = t.checked;
  }
});

document.addEventListener("click", async (ev) => {
  const link = ev.target.closest("a[data-opened]");
  if (link) {
    // Opening the chat to answer it counts as being on it.
    const id = Number(link.dataset.opened);
    const w = latest && latest.waiting.find((x) => x.conversation_id === id);
    if (w && !w.acked_by) takeChat(id, true).catch(() => {});
    return;
  }
  const t = ev.target.closest("button, [data-open]");
  if (!t) return;
  try {
    if (t.dataset.ack) return await takeChat(Number(t.dataset.ack));
    if (t.dataset.open && !ev.target.closest("a, button:not([data-open])")) return showChat(Number(t.dataset.open));
    if (t.dataset.media) return await showMedia(t).catch((e) => toast(e.message, "bad"));
    if (t.id === "chat-back") return closeChat();
    if (t.dataset.tab) { if (openChat) closeChat(); return openTab(t.dataset.tab); }
    if (t.dataset.days) { numbersDays = Number(t.dataset.days); return loadNumbers(); }
    if (t.dataset.toggle) {
      const el = document.getElementById(t.dataset.toggle);
      el.hidden = !el.hidden;
      t.setAttribute("aria-expanded", String(!el.hidden));
      t.textContent = el.hidden ? "Show as table" : "Hide table";
      return;
    }
    if (t.dataset.appearance) return setAppearance(t.dataset.appearance);
    if (t.id === "mode") return setAppearance(document.documentElement.dataset.mode === "dark" ? "light" : "dark");
    if (t.dataset.dismiss) {
      const ok = await ask({
        title: "Mark this chat handled?",
        text: "Use this when the customer was answered another way, such as a phone call. The chat leaves Waiting and its alerts stop.",
        confirm: "Mark handled",
        cancel: "Keep waiting",
      });
      if (!ok) return;
      await api(`/api/conversations/${t.dataset.dismiss}/dismiss`, { method: "POST" });
      toast("Chat marked handled", "good");
      if (openChat) closeChat();
      return poll();
    }
    if (t.dataset.team) {
      if (t.dataset.action === "remove") {
        const who = t.dataset.name || "this person";
        const ok = await ask({
          title: `Remove ${who}?`,
          text: "They stop getting alerts and cannot open Chats. They can ask to join again by signing in.",
          confirm: "Remove",
          cancel: "Keep",
          tone: "danger",
        });
        if (!ok) return;
      }
      await api(`/api/team/${encodeURIComponent(t.dataset.team)}`, { method: "POST", body: JSON.stringify({ action: t.dataset.action }) });
      return loadTeam();
    }
    if (t.dataset.holidayAdd !== undefined) {
      const d = $("#holiday-new").value;
      if (!d) return toast("Pick a date first");
      if (!draftHolidays.includes(d)) draftHolidays = [...draftHolidays, d].sort();
      $("#holidays").innerHTML = holidayList(true);
      $("#holiday-new").value = "";
      return markDirty();
    }
    if (t.dataset.holidayRemove) {
      draftHolidays = draftHolidays.filter((d) => d !== t.dataset.holidayRemove);
      $("#holidays").innerHTML = holidayList(true);
      return markDirty();
    }
    if (t.dataset.shop === "save") return await saveShop();
    if (t.dataset.shop === "reset") { renderShop(); return toast("Changes undone"); }
    if (t.dataset.push === "on") return await pushOn();
    if (t.dataset.push === "off") { await pushOff(); toast("Alerts turned off for this phone"); return renderSettings(); }
    if (t.dataset.push === "test" && window.AlertsMore) return await AlertsMore.test(); // timed: shown after N seconds
    if (t.dataset.push === "test") { await api("/api/push/test", { method: "POST" }); return toast("Test alert sent. It arrives in a few seconds.", "good"); }
    if (t.id === "pending-save") {
      me = await api("/api/me", { method: "POST", body: JSON.stringify({ display_name: $("#pending-name").value }) });
      return toast("Name saved", "good");
    }
    if (t.id === "signout" || t.id === "pending-signout") { await pushOff().catch(() => {}); await clerk.signOut(); return location.reload(); }
    if (t.dataset.signinStep) {
      signin.step = t.dataset.signinStep;
      signin.error = signin.notice = null;
      return renderSignIn();
    }
    if (t.dataset.reveal) {
      const input = document.getElementById(t.dataset.reveal);
      const shown = input.type === "password";
      input.type = shown ? "text" : "password";
      t.setAttribute("aria-pressed", String(shown));
      t.setAttribute("aria-label", shown ? "Hide password" : "Show password");
      t.innerHTML = icon(shown ? "eyeOff" : "eye", "s16");
      return;
    }
  } catch (e) {
    toast(e.message, "bad");
  }
});

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && openChat && !document.querySelector(".overlay")) closeChat();
  if ((ev.key === "Enter" || ev.key === " ") && ev.target.matches("article[data-open]")) {
    ev.preventDefault();
    showChat(Number(ev.target.dataset.open));
  }
});

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && me && me.status === "active") poll();
});

// The service worker tells an open app when a notification's On it worked, or
// which chat a tapped notification is about.
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.addEventListener("message", (ev) => {
    const m = ev.data || {};
    if (m.type === "acked") poll();
    if (m.type === "open" && m.chat) {
      if (me && me.status === "active") showChat(Number(m.chat));
      else location.href = `/?c=${m.chat}`;
    }
  });
}

(async function start() {
  $("#loading").innerHTML = SPINNER;
  $("#signout").innerHTML = icon("logout");
  $("#chat-back").innerHTML = icon("back");
  for (const b of document.querySelectorAll("#tabs button")) b.insertAdjacentHTML("afterbegin", icon(b.dataset.icon));
  paintChrome();
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  if (!C.clerkPublishableKey) {
    $("#loading").innerHTML = '<p class="muted">The server has no CLERK_PUBLISHABLE_KEY yet. Set it in Vercel.</p>';
    return;
  }
  $("#pending-icon").innerHTML = icon("userX");
  try {
    clerk = await loadClerk();
    await route();
  } catch (e) {
    // serp's error state: the notice layout, the whole sentence, one way out.
    $("#loading").innerHTML = `<span class="tile" aria-hidden="true">${icon("alert")}</span>
      <div style="max-width:65ch"><h1>Chats did not open</h1><div class="text"><p>${esc(e.message)}</p></div></div>
      <div class="actions"><button class="btn" onclick="location.reload()">Try again</button></div>`;
    show("loading");
  }
})();
