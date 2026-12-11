// Run by sips with validated strokes and one source image.
const source = sips.images[0];
const scale = Math.min(1, 2048 / Math.max(source.size.width, source.size.height));
const rawWidth = Math.max(1, Math.round(source.size.width * scale));
const rawHeight = Math.max(1, Math.round(source.size.height * scale));
const orientation = Number(source.properties.Orientation) || 1;
const width = orientation >= 5 ? rawHeight : rawWidth;
const height = orientation >= 5 ? rawWidth : rawHeight;
const ctx = new Canvas(width, height).getContext("2d");

// sips.drawImage uses the stored raster; match the browser's EXIF transform.
const transforms = {
    2: [-1, 0, 0, 1, width, 0],
    3: [-1, 0, 0, -1, width, height],
    4: [1, 0, 0, -1, 0, height],
    5: [0, 1, 1, 0, 0, 0],
    6: [0, 1, -1, 0, width, 0],
    7: [0, -1, -1, 0, width, height],
    8: [0, -1, 1, 0, 0, height]
};
ctx.save();
if (transforms[orientation]) ctx.transform(...transforms[orientation]);
ctx.drawImage(source, 0, 0, rawWidth, rawHeight);
ctx.restore();
ctx.lineCap = "round";
ctx.lineJoin = "round";
for (const {points} of strokes) {
    for (const [fraction, color] of [[.014, "white"], [.008, "#e32660"]]) {
        const size = Math.max(1, Math.round(Math.min(width, height) * fraction));
        const [firstX, firstY] = points[0];
        const x = firstX * (width - 1), y = firstY * (height - 1);
        ctx.beginPath();
        if (points.length === 1) {
            ctx.fillStyle = color;
            ctx.arc(x, y, size / 2, 0, Math.PI * 2);
            ctx.fill();
        } else {
            ctx.strokeStyle = color;
            ctx.lineWidth = size;
            ctx.moveTo(x, y);
            for (let i = 1; i < points.length; i++) {
                ctx.lineTo(points[i][0] * (width - 1), points[i][1] * (height - 1));
            }
            ctx.stroke();
        }
    }
}
new Output(ctx, "base-sketch.png", "png").addToQueue();
