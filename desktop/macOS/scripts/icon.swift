import AppKit

let folder = URL(fileURLWithPath: CommandLine.arguments[1])
for size in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let n = size * scale
        let image = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: n, pixelsHigh: n, bitsPerSample: 8,
                                     samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                     colorSpaceName: .deviceRGB, bytesPerRow: n * 4, bitsPerPixel: 32)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: image)
        let context = NSGraphicsContext.current!.cgContext
        context.scaleBy(x: CGFloat(n) / 1024, y: CGFloat(n) / 1024)
        let tile = NSBezierPath(roundedRect: NSRect(x: 96, y: 96, width: 832, height: 832), xRadius: 190, yRadius: 190)
        let demo = CommandLine.arguments.contains("--demo")
        let gradient = NSGradient(
            starting: demo ? NSColor(srgbRed: 0.73, green: 0.41, blue: 1, alpha: 1)
                           : NSColor(srgbRed: 0.22, green: 0.69, blue: 1, alpha: 1),
            ending: demo ? NSColor(srgbRed: 0.35, green: 0.14, blue: 0.75, alpha: 1)
                         : NSColor(srgbRed: 0.12, green: 0.22, blue: 0.85, alpha: 1))!
        gradient.draw(in: tile, angle: -65)
        NSColor.white.setStroke()
        let lines = NSBezierPath()
        lines.lineWidth = 68
        lines.lineCapStyle = .round
        for x: CGFloat in [310, 714] {
            lines.move(to: NSPoint(x: x, y: 627))
            lines.curve(to: NSPoint(x: 512, y: 380), controlPoint1: NSPoint(x: x, y: 470),
                        controlPoint2: NSPoint(x: 512, y: 554))
        }
        lines.stroke()
        for (x,y) in [(310,691), (714,691), (512,322)] {
            let frame = NSRect(x: x-85, y: y-85, width: 170, height: 170)
            let ring = NSBezierPath(ovalIn: frame)
            ring.lineWidth = 58
            ring.stroke()
            if x == 714 {
                NSColor(srgbRed: 0.36, green: 1, blue: 0.85, alpha: 1).setFill()
                ring.fill()
            }
        }
        NSGraphicsContext.restoreGraphicsState()
        let name = "icon_\(size)x\(size)\(scale == 2 ? "@2x" : "").png"
        try image.representation(using: .png, properties: [:])!.write(to: folder.appendingPathComponent(name))
    }
}
