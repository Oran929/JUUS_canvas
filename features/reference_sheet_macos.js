// All inputs are raster crops in canvas selection order, with normalized orientation.
const ctx = new Canvas(sheet.width, sheet.height).getContext("2d");
ctx.fillStyle = "#e5e6e7";
ctx.fillRect(0, 0, sheet.width, sheet.height);
ctx.font = sheet.fontSize + "px Helvetica";
ctx.textBaseline = "middle";
if (sips.images.length !== sheet.tiles.length) throw Error("Missing crop for reference sheet");
sheet.tiles.forEach((tile, i) => {
    ctx.fillStyle = "#232a33";
    ctx.fillRect(tile.left, tile.top, sheet.cell, sheet.header);
    ctx.fillStyle = "white";
    ctx.fillText(tile.label, tile.left + sheet.margin, tile.top + sheet.header / 2);
    ctx.drawImage(sips.images[i], tile.x, tile.y, tile.w, tile.h);
});
new Output(ctx, sheet.filename, "png").addToQueue();
