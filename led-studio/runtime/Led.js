// LED index in wiring order and its x, y, and z coordinates.
//
// Keep the API names for compatible effect scripts.

function Led(index) {
  this.index = index;
  this.x = 0;
  this.y = 0;
  this.z = 0;
  this.color = Color.blackColor();
}
