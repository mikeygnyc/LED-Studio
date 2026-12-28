// 3D light models for the Scene Builder.
// Draw each model at the positions of its light sections.
//
// height is the model height in its own units.
// Divide the model coordinates by this value and reverse the depth axis to match the map.

// GOVEE_KNOWN in engine.py stores the section positions.
// The Setup Wizard uses that data to make the map.

export const MODELS = {
  H7076: { file: 'models/govee-h7076.glb', height: 0.26, size: 0.22, what: 'Govee up-down wall light',
    // How the lit parts of the model are filled in, so the light is drawn as the thing itself and not as dots:
    // panels   a part of the model filled with one section's color. `low` and `high`: the part is two lights, one
    //          above the other (this one's large bottom and top lights), each filled with its own section's color
    // strips   a part cut along its length into sections, bottom to top, each filled with its own color;
    //          side says which of the part's two pieces it is (-1 left, 1 right, as you face the light)
    panels: [{ part: 'MainLight', high: 0, low: 1 }],
    strips: [{ part: 'RGBStrip', side: -1, first: 2, count: 17 }, { part: 'RGBStrip', side: 1, first: 19, count: 17 }] }
};
