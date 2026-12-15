import type { EngineId } from "../../api/types";

/** Short, honest capability notes shown when choosing an engine. */
export const ENGINE_CAPABILITY: Record<EngineId, { fonts: string; arch: string }> = {
  fingerprint_chromium: {
    fonts: "Đã đo: tên font theo hệ điều hành giả lập, không lộ font Linux; canvas, WebGL, âm thanh riêng từng profile. Hình chữ do máy chạy vẽ.",
    arch: "Chỉ chạy trên máy amd64.",
  },
  shardx_chromium: {
    fonts: "Đo 20/11/2026: bề rộng chữ đổi theo persona, không theo máy chạy. Persona là bản capture thiết bị thật, chọn trong 120 máy Windows đã chấm.",
    arch: "Windows 158.0.8127.36 (amd64), macOS arm64 157.0.8103.50. Profile chỉ mở trên đúng hệ điều hành của persona.",
  },
  aliasmode_chromium: {
    fonts: "Chromium 159 (Apostate catalogue): tự compose đồng bộ GPU/WebGPU, CPU, RAM, OS release và font pack theo seed. Đo Pixelscan đạt Consistent · No masking detected (prerelease thử nghiệm).",
    arch: "Windows amd64 / macOS arm64 (159.0.8154.34). Khớp hệ điều hành với máy chạy trên desktop.",
  },
  aliasmode_firefox: {
    fonts: "Firefox 159 (AliasMode Firefox, MPL-2.0): vá C++ tầng engine, tự cô lập WebRTC/Canvas/Text/Audio theo seed và không giới hạn số phiên đồng thời.",
    arch: "Windows amd64 / macOS arm64 (159.0-beta.43). Khớp hệ điều hành với máy chạy trên desktop.",
  },
  chromaphore_chromium: {
    fonts: "Chromium 158 (Chromaphore v2.1.0, mở nguồn): vá C++ GPU/WebGPU/Canvas/Audio/Fonts theo seed, không giới hạn phiên. Đo Pixelscan đạt 5/5 Consistent · No masking detected.",
    arch: "Windows amd64 / Linux amd64 (158.0.8127.36). Hỗ trợ Xem web từ xa (/remote).",
  },
};

export const NOT_QUALIFIED_LABEL = "Thử nghiệm — chỉ dùng môi trường thử nghiệm";
