// Draws the app icon. Usage: swift icon.swift out.iconset
import AppKit

let out = URL(filePath: CommandLine.arguments[1])
try FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)

func draw(_ px: Int) -> Data {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px, bitsPerSample: 8, samplesPerPixel: 4,
                               hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let t = NSAffineTransform()
    t.scale(by: CGFloat(px) / 1024)
    t.concat()
    let tile = NSBezierPath(roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 186, yRadius: 186)
    NSGradient(starting: NSColor(srgbRed: 0.10, green: 0.62, blue: 0.62, alpha: 1), ending: NSColor(srgbRed: 0.05, green: 0.26, blue: 0.46, alpha: 1))!.draw(in: tile, angle: -70)
    NSColor.white.set()
    // One note whose stem rises into an arrow: music being lifted out.
    let head = NSBezierPath(ovalIn: NSRect(x: -128, y: -92, width: 256, height: 184))
    let place = NSAffineTransform()
    place.translateX(by: 440, yBy: 312)
    place.rotate(byDegrees: 20)
    head.transform(using: place as AffineTransform)
    head.fill()
    NSBezierPath(rect: NSRect(x: 500, y: 330, width: 64, height: 330)).fill()
    let tip = NSBezierPath()
    tip.move(to: NSPoint(x: 392, y: 630))
    tip.line(to: NSPoint(x: 672, y: 630))
    tip.line(to: NSPoint(x: 532, y: 800))
    tip.close()
    tip.lineJoinStyle = .round
    tip.lineWidth = 36
    tip.fill()
    tip.stroke()
    return rep.representation(using: .png, properties: [:])!
}
for size in [16, 32, 128, 256, 512] {
    try draw(size).write(to: out.appending(path: "icon_\(size)x\(size).png"))
    try draw(size * 2).write(to: out.appending(path: "icon_\(size)x\(size)@2x.png"))
}
