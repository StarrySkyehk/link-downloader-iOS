import AVFoundation
import PhotosUI
import SwiftUI
import UIKit
import Vision

struct QrScannerView: View {
    @ObservedObject var vm: AppViewModel

    @Environment(\.dismiss) private var dismiss
    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    @State private var torchOn: Bool = false
    @State private var selectedPhoto: PhotosPickerItem?
    @State private var authDenied: Bool = false
    @State private var hasCamera: Bool = UIImagePickerController.isSourceTypeAvailable(.camera)
    @State private var handled: Bool = false

    var body: some View {
        NavigationStack {
            ZStack {
                Color.black.ignoresSafeArea()

                if !hasCamera {
                    VStack(spacing: 12) {
                        Image(systemName: "qrcode.viewfinder")
                            .font(.system(size: 44))
                            .foregroundColor(.white.opacity(0.75))
                        Text("当前设备不支持相机预览")
                            .font(typo.sans(15, weight: .medium))
                            .foregroundColor(.white)
                        Text("可以从相册选择包含二维码的海报或截图")
                            .font(typo.sans(13))
                            .foregroundColor(.white.opacity(0.7))
                    }
                    .padding(24)
                } else if authDenied {
                    VStack(spacing: 12) {
                        Image(systemName: "camera.fill")
                            .font(.system(size: 40))
                            .foregroundColor(.white.opacity(0.75))
                        Text("需要相机权限以扫描二维码")
                            .font(typo.sans(15, weight: .medium))
                            .foregroundColor(.white)
                        Button("前往系统设置开启") {
                            if let u = URL(string: UIApplication.openSettingsURLString) {
                                UIApplication.shared.open(u)
                            }
                        }
                        .font(typo.sans(14, weight: .medium))
                        .foregroundColor(P.accent)
                    }
                    .padding(24)
                } else {
                    CameraQrPreview(torchOn: torchOn) { code in
                        handleDecoded(code)
                    }
                    .ignoresSafeArea()

                    RoundedRectangle(cornerRadius: 20, style: .continuous)
                        .stroke(Color.white.opacity(0.85), lineWidth: 2)
                        .frame(width: 240, height: 240)
                        .shadow(color: .black.opacity(0.45), radius: 12)
                        .allowsHitTesting(false)
                }

                VStack {
                    Spacer()
                    HStack(spacing: 16) {
                        if hasCamera && !authDenied {
                            Button {
                                torchOn.toggle()
                            } label: {
                                Label(torchOn ? "关闭手电" : "手电筒", systemImage: torchOn ? "flashlight.on.fill" : "flashlight.off.fill")
                                    .font(typo.sans(13.5, weight: .medium))
                                    .foregroundColor(.white)
                                    .padding(.horizontal, 16)
                                    .padding(.vertical, 10)
                                    .background(Capsule().fill(Color.black.opacity(0.65)))
                            }
                            .buttonStyle(.plain)
                        }

                        PhotosPicker(selection: $selectedPhoto, matching: .images) {
                            Label("从相册识码", systemImage: "photo.on.rectangle")
                                .font(typo.sans(13.5, weight: .medium))
                                .foregroundColor(.white)
                                .padding(.horizontal, 16)
                                .padding(.vertical, 10)
                                .background(Capsule().fill(Color.black.opacity(0.65)))
                        }
                    }
                    .padding(.bottom, 30)
                }
            }
            .navigationTitle("扫一扫")
            .navigationBarTitleDisplayMode(.inline)
            .toolbarColorScheme(.dark, for: .navigationBar)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { dismiss() }
                        .foregroundColor(.white)
                }
            }
            .onAppear {
                checkCameraPermission()
            }
            .onChange(of: selectedPhoto) { item in
                guard let item else { return }
                Task { await decodePhotoItem(item) }
            }
        }
    }

    private func checkCameraPermission() {
        guard hasCamera else { return }
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .denied, .restricted:
            authDenied = true
        case .notDetermined:
            AVCaptureDevice.requestAccess(for: .video) { ok in
                Task { @MainActor in
                    authDenied = !ok
                }
            }
        case .authorized:
            authDenied = false
        @unknown default:
            authDenied = false
        }
    }

    @MainActor
    private func handleDecoded(_ code: String) {
        let trimmed = code.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !handled else { return }
        handled = true
        torchOn = false
        vm.inputText = trimmed
        dismiss()
        vm.submit(fresh: false)
    }

    private func decodePhotoItem(_ item: PhotosPickerItem) async {
        guard let data = try? await item.loadTransferable(type: Data.self),
              let uiImage = UIImage(data: data),
              let cgImage = uiImage.cgImage else {
            await MainActor.run { vm.toast("无法读取这张图片") }
            return
        }
        let payload: String? = await Task.detached(priority: .userInitiated) {
            let req = VNDetectBarcodesRequest()
            req.symbologies = [.qr, .aztec, .dataMatrix, .microQR]
            let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
            try? handler.perform([req])
            let results = req.results ?? []
            return results.compactMap(\.payloadStringValue).first { !$0.isEmpty }
        }.value

        await MainActor.run {
            selectedPhoto = nil
            if let payload, !payload.isEmpty {
                handleDecoded(payload)
            } else {
                vm.toast("图片里没有识别到二维码")
            }
        }
    }
}

private struct CameraQrPreview: UIViewRepresentable {
    let torchOn: Bool
    let onDetect: (String) -> Void

    func makeCoordinator() -> Coordinator {
        Coordinator(onDetect: onDetect)
    }

    func makeUIView(context: Context) -> PreviewContainerView {
        let view = PreviewContainerView()
        context.coordinator.start(in: view)
        return view
    }

    func updateUIView(_ uiView: PreviewContainerView, context: Context) {
        context.coordinator.setTorch(torchOn)
    }

    static func dismantleUIView(_ uiView: PreviewContainerView, coordinator: Coordinator) {
        coordinator.stop()
    }

    final class PreviewContainerView: UIView {
        var previewLayer: AVCaptureVideoPreviewLayer?

        override func layoutSubviews() {
            super.layoutSubviews()
            previewLayer?.frame = bounds
        }
    }

    final class Coordinator: NSObject, AVCaptureMetadataOutputObjectsDelegate, @unchecked Sendable {
        private let onDetect: (String) -> Void
        private let session = AVCaptureSession()
        private let queue = DispatchQueue(label: "linkdownloader.qr.camera")
        private var didEmit = false

        init(onDetect: @escaping (String) -> Void) {
            self.onDetect = onDetect
        }

        func start(in container: PreviewContainerView) {
            let layer = AVCaptureVideoPreviewLayer(session: session)
            layer.videoGravity = .resizeAspectFill
            layer.frame = container.bounds
            container.layer.addSublayer(layer)
            container.previewLayer = layer

            let s = session
            let delegate = self
            queue.async {
                guard !s.isRunning else { return }
                s.beginConfiguration()
                if let dev = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back),
                   let input = try? AVCaptureDeviceInput(device: dev),
                   s.canAddInput(input) {
                    s.addInput(input)
                }
                let out = AVCaptureMetadataOutput()
                if s.canAddOutput(out) {
                    s.addOutput(out)
                    out.setMetadataObjectsDelegate(delegate, queue: .main)
                    if out.availableMetadataObjectTypes.contains(.qr) {
                        out.metadataObjectTypes = [.qr]
                    }
                }
                s.commitConfiguration()
                s.startRunning()
            }
        }

        func setTorch(_ on: Bool) {
            guard let dev = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back),
                  dev.hasTorch else { return }
            try? dev.lockForConfiguration()
            dev.torchMode = on ? .on : .off
            dev.unlockForConfiguration()
        }

        func stop() {
            setTorch(false)
            let s = session
            queue.async {
                if s.isRunning { s.stopRunning() }
            }
        }

        func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput metadataObjects: [AVMetadataObject], from connection: AVCaptureConnection) {
            guard !didEmit else { return }
            for obj in metadataObjects {
                if let qr = obj as? AVMetadataMachineReadableCodeObject,
                   let str = qr.stringValue, !str.isEmpty {
                    didEmit = true
                    onDetect(str)
                    return
                }
            }
        }
    }
}
