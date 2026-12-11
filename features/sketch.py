"""Render portable annotated originals and numbered image-tool references."""
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile


def render_with_sips(renderer_name, variable, value, sources, output):
    # Only server-generated geometry and validated stroke coordinates enter the script.
    renderer = Path(__file__).with_name(renderer_name).read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="canvas-render-", dir=output.parent) as temp:
        script = Path(temp) / "draw.js"
        script.write_text(f"const {variable} = " + json.dumps(value, allow_nan=False) + ";\n" + renderer,
                          encoding="utf-8")
        subprocess.run(["/usr/bin/sips", "-j", str(script), *(str(path.resolve()) for path in sources)],
                       cwd=temp, check=True, capture_output=True, timeout=45)
        generated = Path(temp) / output.name
        if not generated.is_file() or not generated.stat().st_size:
            raise ValueError("本机图形工具未能导出图片，请重试。")
        generated.replace(output)


def render_sketch(source, sketch, directory):
    output = directory / "base-sketch.png"
    if sys.platform == "darwin":
        render_with_sips("sketch_macos.js", "strokes", sketch["strokes"], [source], output)
    else:
        from PIL import Image, ImageDraw, ImageOps
        with Image.open(source) as original:
            image = ImageOps.exif_transpose(original).convert("RGBA")
        image.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
        width, height = image.size
        draw = ImageDraw.Draw(image)
        for stroke in sketch["strokes"]:
            points = [(round(x * (width - 1)), round(y * (height - 1))) for x, y in stroke["points"]]
            for fraction, color in ((.014, "white"), (.008, "#e32660")):
                size = max(1, round(min(width, height) * fraction))
                if len(points) > 1:
                    draw.line(points, fill=color, width=size, joint="curve")
                # Round caps also make a single tap visible.
                radius = (size - 1) / 2
                for x, y in (points[0], points[-1]):
                    draw.ellipse((x-radius, y-radius, x+radius, y+radius), fill=color)
        image.save(output, "PNG")
    if not output.is_file() or not output.stat().st_size:
        raise ValueError("手绘标注图未能导出，请重试。")
    return output


def reference_sheet_layout(crops, start):
    cols = math.ceil(math.sqrt(len(crops)))
    rows = math.ceil(len(crops) / cols)
    cell = 2048 // cols
    header = max(64, cell // 12)
    margin = max(8, cell // 60)
    tiles = []
    for index, path in enumerate(crops):
        with path.open("rb") as source:
            metadata = source.read(24)
        if len(metadata) != 24 or metadata[:8] != b"\x89PNG\r\n\x1a\n" or metadata[12:16] != b"IHDR":
            raise ValueError(f"参考 #{start + index} 的裁片不是有效的 PNG。")
        source_w, source_h = struct.unpack_from(">II", metadata, 16)
        if not source_w or not source_h:
            raise ValueError(f"参考 #{start + index} 的裁片尺寸有误。")
        x, y = index % cols * cell, index // cols * cell
        scale = min((cell - 2 * margin) / source_w, (cell - header - 2 * margin) / source_h)
        w, h = max(1, round(source_w * scale)), max(1, round(source_h * scale))
        tiles.append(dict(label="#" + str(start + index), left=x, top=y,
                          x=x + (cell - w) // 2, y=y + header + (cell - header - h) // 2, w=w, h=h))
    return dict(width=cols * cell, height=rows * cell, cell=cell, header=header,
                margin=margin, fontSize=max(48, round(header * .7)), tiles=tiles)


def render_reference_sheets(crops, workspace, max_sheets=2):
    """Return (sheet path, ordered reference numbers) without dropping a selected crop."""
    if max_sheets not in (1, 2):
        raise ValueError("参考图版需要一个或两个图片位置。")
    # Bound each sheet at four columns so each reader gets at least 512px per cell.
    per_sheet = 16
    if len(crops) > per_sheet * max_sheets:
        raise ValueError(f"本轮选择了 {len(crops)} 处参考。Gemini 本轮最多能清楚标出 {per_sheet * max_sheets} 处，请分轮发送。")
    if not crops:
        return []
    sheets = []
    count = math.ceil(len(crops) / per_sheet)
    group_size = math.ceil(len(crops) / count)
    for start in range(0, len(crops), group_size):
        group = crops[start:start + group_size]
        sheet = reference_sheet_layout(group, start + 1)
        output = workspace / f"references-sheet-{len(sheets) + 1}.png"
        if sys.platform == "darwin":
            render_with_sips("reference_sheet_macos.js", "sheet", dict(sheet, filename=output.name),
                             group, output)
        else:
            from PIL import Image, ImageDraw, ImageFont
            result = Image.new("RGB", (sheet["width"], sheet["height"]), "#e5e6e7")
            draw = ImageDraw.Draw(result)
            font = ImageFont.load_default(size=sheet["fontSize"])
            for tile, path in zip(sheet["tiles"], group):
                x, y = tile["left"], tile["top"]
                draw.rectangle((x, y, x + sheet["cell"] - 1, y + sheet["header"] - 1), fill="#232a33")
                draw.text((x + sheet["margin"], y + sheet["header"] // 2), tile["label"],
                          fill="white", font=font, anchor="lm")
                with Image.open(path) as original:
                    crop = original.convert("RGBA").resize((tile["w"], tile["h"]), Image.Resampling.LANCZOS)
                    result.paste(crop, (tile["x"], tile["y"]), crop)
            result.save(output, "PNG")
        if not output.is_file() or not output.stat().st_size:
            raise ValueError("参考图版未能导出，请重试。")
        sheets.append((output, list(range(start + 1, start + len(group) + 1))))
    return sheets
