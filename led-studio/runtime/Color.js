// Colors for effect scripts.
//
// Use these color functions in effect scripts. For example, use Color.colorWithRedGreenBlue(1, 0.5, 0).
// Each channel ranges from 0 (off) to 1 (full level).
// RGBW lights have a warm white channel. RGB lights mix their three channels to show warm white.
//
// The module keeps the API names for compatible effect scripts.

function Color(r, g, b, white) {
  this.r = r;
  this.g = g;
  this.b = b;
  this.white = white;
}

// Check if the target light has a separate white LED.
function lightsHaveWhite() {
  return typeof defaultStrip !== 'undefined' && !!defaultStrip && defaultStrip.ledProfileName === 'rgbw';
}

// Convert hue, saturation, and value to [red, green, blue].
// Limit saturation and value to 0 through 1. Use red if hue is outside this range.
function hsv2Rgb(h, s, v) {
  s = s > 1 ? 1 : s < 0 ? 0 : s;
  v = v > 1 ? 1 : v < 0 ? 0 : v;
  var sector = Math.floor(h * 6), along = h * 6 - sector;
  var low = v * (1 - s), falling = v * (1 - along * s), rising = v * (1 - (1 - along) * s);
  if (sector === 0) { return [v, rising, low]; }
  if (sector === 1) { return [falling, v, low]; }
  if (sector === 2) { return [low, v, rising]; }
  if (sector === 3) { return [low, falling, v]; }
  if (sector === 4) { return [rising, low, v]; }
  if (sector === 5) { return [v, low, falling]; }
  return [v, low, low];
}

// Return hue in whole degrees from 0 through 359. Use 0 for gray.
function rgb2h(r, g, b) {
  var top = Math.max(r, g, b), spread = top - Math.min(r, g, b), degrees;
  if (spread === 0) { return 0; }
  if (top === r) { degrees = 60 * ((g - b) / spread); }
  else if (top === g) { degrees = 60 * ((b - r) / spread) + 120; }
  else { degrees = 60 * ((r - g) / spread) + 240; }
  if (degrees < 0) { degrees += 360; }
  return Math.round(degrees);
}

// Return an integer from min through max. With one argument, use 0 to that value, exclusive.
// With no arguments, use 0 or 1.
function getRandomInt(min, max) {
  if (min === undefined) { min = 0; max = 1; }
  else if (max === undefined) { max = min - 1; min = 0; }
  return min + Math.floor(Math.random() * (max - min + 1));
}

// Return a number from min to max, exclusive. With one argument, use 0 to that value, exclusive.
// With no arguments, use 0 to 1, exclusive.
function getRandomReal(min, max) {
  if (min === undefined) { min = 0; max = 1; }
  else if (max === undefined) { max = min; min = 0; }
  return min + Math.random() * (max - min);
}

// Color constructors

Color.colorWithRedGreenBlue = function (r, g, b) {
  return new Color(r, g, b, 0);
};

Color.colorWithRedGreenBlueWhite = function (r, g, b, white) {
  return new Color(r, g, b, white);
};

// Send the three values to their respective channels, also on lights with additional channels.
Color.colorWithRedBlueWhite = function (first, second, third) {
  return new Color(first, second, third, 0);
};

Color.colorWithAmberWarmWhiteCoolWhite = function (first, second, third) {
  return new Color(first, second, third, 0);
};

// "0xRRGGBB", "#RRGGBB" or "RRGGBB"; two more digits on the end set the white LED.
Color.colorWithHexString = function (text) {
  var digits = String(text).replace('#', '').replace('0x', '');
  var channel = function (at) { return parseInt(digits.substr(at, 2), 16) / 255; };
  return new Color(channel(0), channel(2), channel(4), digits.length === 8 ? channel(6) : 0);
};

Color.colorWithHueSaturationValue = function (h, s, v) {
  var mixed = hsv2Rgb(h, s, v);
  return new Color(mixed[0], mixed[1], mixed[2], 0);
};

Color.blackColor = function () {
  return new Color(0, 0, 0, 0);
};

// Use the white LED if available, or set all RGB channels to full level.
Color.whiteColor = function () {
  return lightsHaveWhite() ? new Color(0, 0, 0, 1) : new Color(1, 1, 1, 0);
};

// Color operations

// Decrease the color level. A ratio of 0 keeps the level. A ratio of 1 sets it to off.
Color.prototype.colorDimmedBy = function (ratio) {
  var kept = 1 - (ratio > 1 ? 1 : ratio < 0 ? 0 : ratio);
  return new Color(this.r * kept, this.g * kept, this.b * kept, lightsHaveWhite() ? this.white * kept : 0);
};

// Add two colors. Omit the separate white channel.
Color.prototype.colorByAdding = function (other) {
  return new Color(this.r + other.r, this.g + other.g, this.b + other.b, 0);
};

// Interpolate the colors. At 0, use this color. At 1, use the other color.
Color.prototype.colorByMixingRatio = function (other, ratio) {
  var kept = 1 - (ratio > 1 ? 1 : ratio < 0 ? 0 : ratio);
  return new Color(this.r * kept + other.r * ratio, this.g * kept + other.g * ratio, this.b * kept + other.b * ratio,
    lightsHaveWhite() ? this.white * kept + other.white * ratio : 0);
};

// Return hue from 0 to 1.
Color.prototype.hue = function () {
  return rgb2h(this.r, this.g, this.b) / 360;
};

Color.prototype.isBlack = function () {
  return this.r === 0 && this.g === 0 && this.b === 0 && this.white === 0;
};
