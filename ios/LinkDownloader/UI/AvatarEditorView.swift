import SwiftUI
import UIKit

struct AvatarEditorView: View {
    let edit: AvatarEdit
    let onCancel: () -> Void
    let onPickOther: () -> Void
    let onSave: (UIImage, CropState, UIImage?) -> Void

    @State private var currentImg: UIImage
    @State private var rot: Int = 0
    @State private var zoom: CGFloat = 1.0
    @State private var cxNorm: CGFloat = 0.5
    @State private var cyNorm: CGFloat = 0.5
    @State private var dragStartNorm: CGPoint?
    @State private var pinchStartZoom: CGFloat?

    private let maxZoom: CGFloat = 6.0

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    init(
        edit: AvatarEdit,
        onCancel: @escaping () -> Void,
        onPickOther: @escaping () -> Void,
        onSave: @escaping (UIImage, CropState, UIImage?) -> Void
    ) {
        self.edit = edit
        self.onCancel = onCancel
        self.onPickOther = onPickOther
        self.onSave = onSave
        _currentImg = State(initialValue: edit.image)
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 14) {
                Text("双指缩放、拖动，选出圆圈里的部分；双击复位")
                    .font(typo.sans(13))
                    .foregroundColor(P.text3)
                    .padding(.top, 6)

                GeometryReader { geo in
                    let side = geo.size.width
                    let radius = max(1, side / 2 - 22)
                    let minDim = max(1, min(currentImg.size.width, currentImg.size.height))
                    let baseScale = (2 * radius) / minDim
                    let scale = baseScale * zoom
                    let dispW = currentImg.size.width * scale
                    let dispH = currentImg.size.height * scale
                    let offsetX = (0.5 - cxNorm) * dispW
                    let offsetY = (0.5 - cyNorm) * dispH

                    ZStack {
                        Color(hex: 0x1C1C1B)
                        Image(uiImage: currentImg)
                            .resizable()
                            .frame(width: dispW, height: dispH)
                            .offset(x: offsetX, y: offsetY)

                        // Circular cutout mask
                        Canvas { ctx, sz in
                            var path = Path(CGRect(origin: .zero, size: sz))
                            let circleRect = CGRect(x: sz.width / 2 - radius, y: sz.height / 2 - radius, width: radius * 2, height: radius * 2)
                            path.addEllipse(in: circleRect)
                            ctx.fill(path, with: .color(Color(hex: 0x141413, alpha: 0.64)), style: FillStyle(eoFill: true))
                            ctx.stroke(Path(ellipseIn: circleRect), with: .color(Color.white.opacity(0.92)), lineWidth: 2)
                        }
                        .allowsHitTesting(false)
                    }
                    .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                    .gesture(
                        DragGesture()
                            .onChanged { value in
                                if dragStartNorm == nil { dragStartNorm = CGPoint(x: cxNorm, y: cyNorm) }
                                let start = dragStartNorm!
                                let dxNorm = value.translation.width / max(1, dispW)
                                let dyNorm = value.translation.height / max(1, dispH)
                                clampCenter(
                                    cx: start.x - dxNorm,
                                    cy: start.y - dyNorm,
                                    radius: radius,
                                    scale: scale
                                )
                            }
                            .onEnded { _ in
                                dragStartNorm = nil
                            }
                    )
                    .simultaneousGesture(
                        MagnificationGesture()
                            .onChanged { factor in
                                if pinchStartZoom == nil { pinchStartZoom = zoom }
                                zoom = min(maxZoom, max(1.0, (pinchStartZoom ?? 1.0) * factor))
                                clampCenter(cx: cxNorm, cy: cyNorm, radius: radius, scale: baseScale * zoom)
                            }
                            .onEnded { _ in
                                pinchStartZoom = nil
                            }
                    )
                    .onTapGesture(count: 2) {
                        withAnimation(.easeOut(duration: 0.2)) {
                            zoom = 1.0
                            cxNorm = 0.5
                            cyNorm = 0.5
                        }
                    }
                }
                .aspectRatio(1, contentMode: .fit)
                .padding(.horizontal, 16)

                // Zoom slider
                HStack(spacing: 10) {
                    RoundIcon(icon: "zoom_out", size: 38, iconSize: 19) {
                        zoom = max(1.0, zoom / 1.25)
                    }
                    Slider(value: $zoom, in: 1.0...maxZoom)
                        .tint(P.text3)
                    RoundIcon(icon: "zoom_in", size: 38, iconSize: 19) {
                        zoom = min(maxZoom, zoom * 1.25)
                    }
                }
                .padding(.horizontal, 16)

                // Previews + Rotate + Change Photo
                HStack(spacing: 12) {
                    circlePreview(size: 52)
                    circlePreview(size: 32)
                    Spacer()
                    OutlineButton("旋转", icon: "rotate") {
                        rotate90()
                    }
                    OutlineButton("换一张", icon: "image") {
                        onPickOther()
                    }
                }
                .padding(.horizontal, 16)

                Spacer()
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("编辑头像")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { onCancel() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存") {
                        let rendered = renderResult(size: 512)
                        let st = CropState(cx: Double(cxNorm), cy: Double(cyNorm), zoom: Double(zoom), rot: rot)
                        onSave(rendered, st, edit.isNew ? edit.image : nil)
                    }
                    .foregroundColor(P.accent)
                }
            }
        }
        .onAppear {
            if let st = edit.state {
                let turns = ((st.rot % 360) / 90)
                var img = edit.image
                for _ in 0..<turns {
                    img = rotateImageCW90(img)
                }
                currentImg = img
                rot = st.rot % 360
                zoom = CGFloat(min(Double(maxZoom), max(1.0, st.zoom)))
                cxNorm = CGFloat(st.cx)
                cyNorm = CGFloat(st.cy)
            }
        }
    }

    private func circlePreview(size: CGFloat) -> some View {
        let minDim = max(1, min(currentImg.size.width, currentImg.size.height))
        let baseScale = size / minDim
        let dispW = currentImg.size.width * baseScale * zoom
        let dispH = currentImg.size.height * baseScale * zoom
        let ox = (0.5 - cxNorm) * dispW
        let oy = (0.5 - cyNorm) * dispH
        return ZStack {
            Image(uiImage: currentImg)
                .resizable()
                .frame(width: dispW, height: dispH)
                .offset(x: ox, y: oy)
        }
        .frame(width: size, height: size)
        .clipShape(Circle())
        .overlay(Circle().stroke(P.border, lineWidth: 1))
    }

    private func clampCenter(cx: CGFloat, cy: CGFloat, radius: CGFloat, scale: CGFloat) {
        let w = currentImg.size.width
        let h = currentImg.size.height
        let imgR = radius / max(0.0001, scale)
        let rNormX = imgR / max(1, w)
        let rNormY = imgR / max(1, h)
        cxNorm = (w - 2 * imgR <= 0) ? 0.5 : min(1 - rNormX, max(rNormX, cx))
        cyNorm = (h - 2 * imgR <= 0) ? 0.5 : min(1 - rNormY, max(rNormY, cy))
    }

    private func rotate90() {
        currentImg = rotateImageCW90(currentImg)
        let oldCx = cxNorm
        cxNorm = 1.0 - cyNorm
        cyNorm = oldCx
        rot = (rot + 90) % 360
    }

    private func rotateImageCW90(_ img: UIImage) -> UIImage {
        let newSize = CGSize(width: img.size.height, height: img.size.width)
        let renderer = UIGraphicsImageRenderer(size: newSize)
        return renderer.image { ctx in
            ctx.cgContext.translateBy(x: newSize.width / 2, y: newSize.height / 2)
            ctx.cgContext.rotate(by: .pi / 2)
            img.draw(in: CGRect(x: -img.size.width / 2, y: -img.size.height / 2, width: img.size.width, height: img.size.height))
        }
    }

    private func renderResult(size targetPx: CGFloat) -> UIImage {
        let minDim = min(currentImg.size.width, currentImg.size.height)
        let cropSide = minDim / zoom
        let centerX = cxNorm * currentImg.size.width
        let centerY = cyNorm * currentImg.size.height
        let originX = min(max(0, centerX - cropSide / 2), currentImg.size.width - cropSide)
        let originY = min(max(0, centerY - cropSide / 2), currentImg.size.height - cropSide)
        let cropRect = CGRect(x: originX, y: originY, width: cropSide, height: cropSide)

        let format = UIGraphicsImageRendererFormat()
        format.scale = 1.0
        let renderer = UIGraphicsImageRenderer(size: CGSize(width: targetPx, height: targetPx), format: format)
        return renderer.image { ctx in
            let outRect = CGRect(x: 0, y: 0, width: targetPx, height: targetPx)
            ctx.cgContext.addEllipse(in: outRect)
            ctx.cgContext.clip()

            if let cg = currentImg.cgImage,
               let cropped = cg.cropping(to: CGRect(
                   x: cropRect.origin.x * currentImg.scale,
                   y: cropRect.origin.y * currentImg.scale,
                   width: cropRect.width * currentImg.scale,
                   height: cropRect.height * currentImg.scale
               )) {
                UIImage(cgImage: cropped).draw(in: outRect)
            } else {
                let drawScale = targetPx / cropSide
                let dx = -originX * drawScale
                let dy = -originY * drawScale
                currentImg.draw(in: CGRect(x: dx, y: dy, width: currentImg.size.width * drawScale, height: currentImg.size.height * drawScale))
            }
        }
    }
}
