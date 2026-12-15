import { Modal } from "../../components/Dialog";
import { Kbd } from "../../components/Kbd";
import { MOD_LABEL } from "../../lib/hotkeys";
import { useUi } from "../../lib/ui";

const GROUPS: { title: string; items: { keys: string[]; label: string }[] }[] = [
  {
    title: "Chung",
    items: [
      { keys: [`${MOD_LABEL}`, "K"], label: "Mở bảng lệnh (tìm profile, proxy, thao tác)" },
      { keys: ["/"], label: "Tới ô tìm kiếm của trang" },
      { keys: ["n"], label: "Tạo profile (quản trị)" },
      { keys: ["?"], label: "Mở bảng phím tắt này" },
      { keys: ["Esc"], label: "Đóng bảng/hộp thoại, hoặc bỏ chọn" },
    ],
  },
  {
    title: "Danh sách profile",
    items: [
      { keys: ["j"], label: "Dòng tiếp theo" },
      { keys: ["k"], label: "Dòng phía trên" },
      { keys: ["x"], label: "Chọn / bỏ chọn dòng đang đứng" },
      { keys: ["Enter"], label: "Mở bảng nhanh của profile" },
      { keys: ["Shift", "F10"], label: "Mở menu thao tác của dòng (hoặc chuột phải)" },
    ],
  },
];

export function ShortcutsDialog() {
  const ui = useUi();
  return (
    <Modal
      open={ui.shortcutsOpen}
      onOpenChange={ui.setShortcutsOpen}
      title="Phím tắt"
      description="Phím tắt không hoạt động khi bạn đang gõ trong ô nhập."
      size="sm"
    >
      <div className="shortcuts">
        {GROUPS.map((g) => (
          <section key={g.title} className="shortcuts__group">
            <h3 className="shortcuts__title">{g.title}</h3>
            <dl className="shortcuts__list">
              {g.items.map((it) => (
                <div key={it.label} className="shortcuts__row">
                  <dt className="shortcuts__keys">
                    {it.keys.map((k, i) => (
                      <span key={k}>
                        {i > 0 && <span className="shortcuts__plus">+</span>}
                        <Kbd>{k}</Kbd>
                      </span>
                    ))}
                  </dt>
                  <dd className="shortcuts__label">{it.label}</dd>
                </div>
              ))}
            </dl>
          </section>
        ))}
      </div>
    </Modal>
  );
}
