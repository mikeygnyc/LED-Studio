// Frame with one color for each LED. An effect plays a sequence of frames.
//
// Keep the API names for compatible effect scripts.

function Frame(size) {
  this.size = size;
  this.colors = [];
  for (var i = 0; i < size; i++) { this.colors.push(Color.blackColor()); }
}

// Create a frame in which all LEDs are off.
Frame.frameWithLedCount = function (size) {
  return new Frame(size);
};

// Create the specified number of frames with all LEDs off.
Frame.framesWithLedCountFramesCount = function (ledCount, frameCount) {
  var frames = [];
  for (var i = 0; i < frameCount; i++) { frames.push(new Frame(ledCount)); }
  return frames;
};

// Set the LED color from a copy of the input. Later changes to the input do not change this frame.
Frame.prototype.setColorForLedAtIndex = function (color, index) {
  this.colors[index] = new Color(color.r, color.g, color.b, color.white);
};

Frame.prototype.colorOfLedAtIndex = function (index) {
  return this.colors[index];
};

Frame.prototype.setColorForAllLeds = function (color) {
  for (var i = 0; i < this.size; i++) { this.colors[i] = color; }
};

// Set every LED color in order from the input list.
Frame.prototype.setColorsFromBuffer = function (buffer) {
  for (var i = 0; i < this.size; i++) { this.colors[i] = buffer[i]; }
};

// Set an LED color at a lower level. A ratio of 0 keeps the level. A ratio of 1 sets it to off.
Frame.prototype.setColorDimmedByForLedAtIndex = function (color, ratio, index) {
  var kept = 1 - (ratio > 1 ? 1 : ratio < 0 ? 0 : ratio);
  this.colors[index] = new Color(color.r * kept, color.g * kept, color.b * kept, color.white * kept);
};

Frame.prototype.setHSVForLedAtIndex = function (h, s, v, index) {
  this.colors[index] = Color.colorWithHueSaturationValue(h, s, v);
};
