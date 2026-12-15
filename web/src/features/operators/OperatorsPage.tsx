import { KeyRound, Lock, LockOpen, Pencil, Plus, ShieldCheck, Trash2, UserPlus, UsersRound } from "lucide-react";
import { useMemo, useRef, useState, type FormEvent } from "react";
import { errorMessage, isApiError } from "../../api/client";
import {
  useCreateOperator,
  useDeleteGrant,
  useDeleteOperator,
  useGrants,
  useGroups,
  useOperators,
  usePatchOperator,
  useProfiles,
  useUpsertGrant,
} from "../../api/hooks";
import {
  isAdminOperator,
  type Grant,
  type GrantFlags,
  type GrantTargetKind,
  type Operator,
  type ProfileSummary,
  type Role,
} from "../../api/types";
import { Avatar } from "../../components/Avatar";
import { Badge } from "../../components/Badge";
import { Button, IconButton } from "../../components/Button";
import { Checkbox } from "../../components/Checkbox";
import { Combobox } from "../../components/Combobox";
import { ConfirmDialog, Modal } from "../../components/Dialog";
import { Field, FieldGroup } from "../../components/Field";
import { Select } from "../../components/Select";
import { ApiErrorAlert, EmptyState, ErrorState, InlineAlert, LoadingBlock, Skeleton } from "../../components/States";
import { useToast } from "../../components/Toast";
import { cx } from "../../lib/cx";
import { formatDateTime } from "../../lib/format";
import { useDebounced } from "../../lib/hooks";
import { GRANT_FLAG_LABEL, ROLE_LABEL } from "../../lib/labels";
import { useCurrentUser } from "../auth/CurrentUser";
import { PageHeader } from "../shell/AppShell";

const SIGN_OUT_NOTE = "Thay đổi này đăng xuất người đó khỏi mọi phiên đang mở; họ cần đăng nhập lại.";
const FLAGS = Object.keys(GRANT_FLAG_LABEL) as (keyof GrantFlags)[];
const EMAIL_RE = /^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$/;

// --- create operator ------------------------------------------------------------

type CreateErrors = Partial<Record<"email" | "name" | "password" | "confirm", string>>;

function CreateOperatorDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const create = useCreateOperator();
  const toast = useToast();
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [role, setRole] = useState<Role>("staff");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [errors, setErrors] = useState<CreateErrors>({});
  const bodyRef = useRef<HTMLDivElement>(null);

  const reset = () => {
    setEmail("");
    setName("");
    setRole("staff");
    setPassword("");
    setConfirm("");
    setErrors({});
    create.reset();
  };
  const change = (o: boolean) => {
    onOpenChange(o);
    if (!o) window.setTimeout(reset, 200);
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (create.isPending) return;
    const errs: CreateErrors = {};
    if (!EMAIL_RE.test(email.trim())) errs.email = "Email chưa đúng định dạng.";
    if (!name.trim()) errs.name = "Nhập tên hiển thị.";
    if (password.length < 12) errs.password = "Mật khẩu cần ít nhất 12 ký tự.";
    else if (new Set(password).size < 6) errs.password = "Mật khẩu cần ít nhất 6 ký tự khác nhau.";
    if (confirm !== password) errs.confirm = "Hai mật khẩu chưa khớp.";
    setErrors(errs);
    if (Object.keys(errs).length) {
      window.setTimeout(() => bodyRef.current?.querySelector<HTMLElement>("[aria-invalid=true]")?.focus(), 20);
      return;
    }
    create.mutate(
      { email: email.trim(), name: name.trim(), role, password },
      {
        onSuccess: (op) => {
          toast.notify({
            tone: "success",
            title: "Đã tạo tài khoản",
            description: `${op.name} (${ROLE_LABEL[op.role]})${op.role === "admin" ? " — sẽ phải bật xác thực hai lớp khi đăng nhập lần đầu." : ""}`,
          });
          change(false);
        },
        onError: (err) => {
          if (!isApiError(err)) return;
          if (err.code === "email_taken" || err.code === "bad_email") setErrors({ email: err.message });
          if (err.code === "weak_password") setErrors({ password: err.message });
        },
      },
    );
  };

  const fieldErr = isApiError(create.error) && ["email_taken", "bad_email", "weak_password"].includes(create.error.code);

  return (
    <Modal
      open={open}
      onOpenChange={change}
      title="Thêm nhân sự"
      description="Bạn đặt mật khẩu ban đầu và tự gửi cho người đó qua kênh an toàn."
      onSubmit={submit}
      modalLock
      footer={
        <>
          <Button variant="secondary" onClick={() => change(false)}>
            Hủy
          </Button>
          <Button type="submit" variant="primary" icon={UserPlus} loading={create.isPending}>
            Tạo tài khoản
          </Button>
        </>
      }
    >
      <div className="stack-4" ref={bodyRef}>
        <div className="grid-2">
          <Field label="Email" required error={errors.email}>
            {(f) => (
              <input
                {...f}
                className="input"
                type="email"
                value={email}
                maxLength={254}
                onChange={(e) => {
                  setEmail(e.target.value);
                  if (errors.email) setErrors((x) => ({ ...x, email: undefined }));
                }}
                autoComplete="off"
              />
            )}
          </Field>
          <Field label="Tên hiển thị" required error={errors.name}>
            {(f) => (
              <input
                {...f}
                className="input"
                value={name}
                maxLength={120}
                onChange={(e) => {
                  setName(e.target.value);
                  if (errors.name) setErrors((x) => ({ ...x, name: undefined }));
                }}
                autoComplete="off"
              />
            )}
          </Field>
        </div>
        <Field
          label="Vai trò"
          hint={
            role === "admin"
              ? "Quản trị có mọi quyền và bắt buộc bật xác thực hai lớp."
              : "Nhân viên chỉ thấy profile được giao hoặc được cấp quyền."
          }
        >
          {(f) => (
            <Select
              id={f.id}
              ariaDescribedBy={f["aria-describedby"]}
              value={role}
              onValueChange={(v) => setRole(v as Role)}
              options={[
                { value: "staff", label: ROLE_LABEL.staff },
                { value: "admin", label: ROLE_LABEL.admin },
              ]}
            />
          )}
        </Field>
        <div className="grid-2">
          <Field label="Mật khẩu ban đầu" required error={errors.password} hint="Ít nhất 12 ký tự, 6 ký tự khác nhau.">
            {(f) => (
              <input
                {...f}
                className="input"
                type="password"
                value={password}
                maxLength={256}
                onChange={(e) => {
                  setPassword(e.target.value);
                  if (errors.password) setErrors((x) => ({ ...x, password: undefined }));
                }}
                autoComplete="new-password"
                data-1p-ignore
                data-lpignore="true"
              />
            )}
          </Field>
          <Field label="Nhập lại mật khẩu" required error={errors.confirm}>
            {(f) => (
              <input
                {...f}
                className="input"
                type="password"
                value={confirm}
                maxLength={256}
                onChange={(e) => {
                  setConfirm(e.target.value);
                  if (errors.confirm) setErrors((x) => ({ ...x, confirm: undefined }));
                }}
                autoComplete="new-password"
                data-1p-ignore
                data-lpignore="true"
              />
            )}
          </Field>
        </div>
        {create.isError && !fieldErr && <ApiErrorAlert error={create.error} title="Chưa tạo được tài khoản" />}
      </div>
    </Modal>
  );
}

// --- grants -----------------------------------------------------------------------

const NO_FLAGS: GrantFlags = { can_run: false, can_view_credentials: false, can_edit_config: false, can_export_session: false };

function ProfilePicker({
  value,
  onChange,
  error,
}: {
  value: ProfileSummary | null;
  onChange: (p: ProfileSummary | null) => void;
  error?: string;
}) {
  const [query, setQuery] = useState("");
  const q = useDebounced(query.trim(), 250);
  const list = useProfiles({ q: q || undefined, page_size: 30, sort: "name" });
  return (
    <Field label="Profile" required error={error}>
      {(f) => (
        <Combobox<ProfileSummary>
          id={f.id}
          ariaDescribedBy={f["aria-describedby"]}
          ariaInvalid={Boolean(error)}
          value={value}
          onChange={onChange}
          items={list.data?.items ?? []}
          getKey={(p) => p.id}
          getLabel={(p) => p.name}
          renderItem={(p) => (
            <span className="proxy-option">
              <span className="proxy-option__label">{p.name}</span>
              <span className="small muted">
                {p.engine_label}
                {p.group ? ` · ${p.group.name}` : ""}
                {p.fixture ? " · Mẫu" : ""}
              </span>
            </span>
          )}
          query={query}
          onQueryChange={setQuery}
          placeholder="Chọn profile…"
          searchPlaceholder="Gõ tên profile…"
          searchLabel="Tìm profile"
          loading={list.isFetching}
          errorText={list.isError ? list.error.message : null}
          emptyText={q ? `Không có profile khớp “${q}”.` : "Không có profile."}
        />
      )}
    </Field>
  );
}

function GrantForm({ operator, editing, onDone }: { operator: Operator; editing: Grant | null; onDone: () => void }) {
  const groups = useGroups();
  const upsert = useUpsertGrant(operator.id);
  const toast = useToast();
  const [kind, setKind] = useState<GrantTargetKind>(editing?.target_kind ?? "group");
  const [groupId, setGroupId] = useState<string | null>(editing?.target_kind === "group" ? editing.target_id : null);
  const [profile, setProfile] = useState<ProfileSummary | null>(null);
  const [flags, setFlags] = useState<GrantFlags>(
    editing
      ? {
          can_run: editing.can_run,
          can_view_credentials: editing.can_view_credentials,
          can_edit_config: editing.can_edit_config,
          can_export_session: editing.can_export_session,
        }
      : { ...NO_FLAGS, can_run: true },
  );
  const [targetError, setTargetError] = useState<string | undefined>(undefined);

  const targetId = editing ? editing.target_id : kind === "group" ? groupId : (profile?.id ?? null);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (upsert.isPending) return;
    if (!targetId) {
      setTargetError(kind === "group" ? "Chọn một nhóm." : "Chọn một profile.");
      return;
    }
    setTargetError(undefined);
    upsert.mutate(
      { target_kind: editing ? editing.target_kind : kind, target_id: targetId, ...flags },
      {
        onSuccess: () => {
          toast.notify({ tone: "success", title: "Đã lưu quyền", description: `${operator.name} đã bị đăng xuất để áp dụng quyền mới.` });
          onDone();
        },
      },
    );
  };

  return (
    <form className="grant-form stack-4" onSubmit={submit} noValidate>
      <h3 className="section__title">
        {editing ? `Sửa quyền trên ${editing.target_kind === "group" ? "nhóm" : "profile"} ${editing.target_name ?? ""}` : "Cấp quyền mới"}
      </h3>
      {!editing && (
        <FieldGroup legend="Áp dụng cho">
          <div className="segmented" role="radiogroup" aria-label="Loại đối tượng">
            {(["group", "profile"] as GrantTargetKind[]).map((k) => (
              <label key={k} className={cx("segmented__item", kind === k && "is-selected")}>
                <input type="radio" name="grant-kind" value={k} checked={kind === k} onChange={() => setKind(k)} />
                {k === "group" ? "Cả nhóm" : "Một profile"}
              </label>
            ))}
          </div>
        </FieldGroup>
      )}
      {!editing && kind === "group" && (
        <Field label="Nhóm" required error={targetError}>
          {(f) => (
            <Select
              id={f.id}
              ariaInvalid={Boolean(targetError)}
              value={groupId ?? undefined}
              placeholder={groups.isPending ? "Đang tải nhóm…" : "Chọn nhóm…"}
              onValueChange={(v) => {
                setGroupId(v);
                setTargetError(undefined);
              }}
              options={(groups.data ?? []).map((g) => ({ value: g.id, label: g.name, hint: `${g.profiles}` }))}
            />
          )}
        </Field>
      )}
      {!editing && kind === "profile" && (
        <ProfilePicker
          value={profile}
          onChange={(p) => {
            setProfile(p);
            setTargetError(undefined);
          }}
          error={targetError}
        />
      )}
      <FieldGroup legend="Quyền">
        <div className="stack-2">
          {FLAGS.map((k) => (
            <Checkbox
              key={k}
              checked={flags[k]}
              onCheckedChange={(v) => setFlags((x) => ({ ...x, [k]: v }))}
              label={GRANT_FLAG_LABEL[k]}
              description={
                k === "can_view_credentials"
                  ? "Copy mật khẩu và xem mã 2FA của tài khoản gắn với profile (cần bật xác thực hai lớp)."
                  : k === "can_export_session"
                    ? "Xuất file cookie của profile (được ghi nhật ký hoạt động)."
                    : undefined
              }
            />
          ))}
        </div>
      </FieldGroup>
      <InlineAlert tone="warning" live={false}>
        {SIGN_OUT_NOTE}
      </InlineAlert>
      {upsert.isError && <ApiErrorAlert error={upsert.error} title="Chưa lưu được quyền" />}
      <div className="row-end">
        <Button variant="secondary" onClick={onDone}>
          Hủy
        </Button>
        <Button type="submit" variant="primary" icon={ShieldCheck} loading={upsert.isPending}>
          Lưu quyền
        </Button>
      </div>
    </form>
  );
}

function GrantsDialog({ operator, onClose }: { operator: Operator; onClose: () => void }) {
  const [open, setOpen] = useState(true);
  const grants = useGrants(operator.id);
  const del = useDeleteGrant(operator.id);
  const toast = useToast();
  const [mode, setMode] = useState<"list" | "new" | Grant>("list");
  const [toDelete, setToDelete] = useState<Grant | null>(null);

  const close = () => {
    setOpen(false);
    window.setTimeout(onClose, 200);
  };

  return (
    <Modal
      open={open}
      onOpenChange={(o) => {
        if (!o) close();
      }}
      size="lg"
      title={`Quyền của ${operator.name}`}
      description={operator.email}
    >
      <div className="stack-4">
        {operator.role === "admin" ? (
          <InlineAlert tone="info" live={false}>
            Quản trị viên có mọi quyền trên mọi profile. Quyền riêng dưới đây chỉ có tác dụng khi người này là nhân viên.
          </InlineAlert>
        ) : (
          <p className="muted small">
            Nhân viên thấy profile được giao cho họ (Phụ trách — được mở profile đó) và profile thuộc nhóm/profile được cấp quyền dưới đây.
          </p>
        )}
        {mode === "list" ? (
          <>
            <div className="row-between">
              <h3 className="section__title">Quyền đã cấp</h3>
              <Button size="sm" variant="primary" icon={Plus} onClick={() => setMode("new")}>
                Cấp quyền
              </Button>
            </div>
            {grants.isPending ? (
              <LoadingBlock lines={3} label="Đang tải quyền…" />
            ) : grants.isError ? (
              <ErrorState error={grants.error} onRetry={() => void grants.refetch()} compact />
            ) : grants.data.length === 0 ? (
              <EmptyState icon={KeyRound} title="Chưa cấp quyền nào" compact>
                Người này chỉ thấy profile được giao trực tiếp.
              </EmptyState>
            ) : (
              <div className="table-wrap table-wrap--plain">
                <table className="table table--compact">
                  <thead>
                    <tr>
                      <th scope="col">Đối tượng</th>
                      {FLAGS.map((k) => (
                        <th scope="col" key={k} className="col-flag">
                          {GRANT_FLAG_LABEL[k]}
                        </th>
                      ))}
                      <th scope="col" className="col-actions">
                        Thao tác
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {grants.data.map((g) => (
                      <tr key={g.id}>
                        <td>
                          <span className="stack-0">
                            <span>{g.target_name ?? "(đã xóa)"}</span>
                            <span className="small muted">{g.target_kind === "group" ? "Nhóm" : "Profile"}</span>
                          </span>
                        </td>
                        {FLAGS.map((k) => (
                          <td key={k} className="col-flag">
                            {g[k] ? <Badge tone="success">Có</Badge> : <span className="muted">Không</span>}
                          </td>
                        ))}
                        <td className="col-actions">
                          <span className="row-actions">
                            <IconButton
                              size="sm"
                              icon={Pencil}
                              label={`Sửa quyền trên ${g.target_name ?? "đối tượng"}`}
                              onClick={() => setMode(g)}
                            />
                            <IconButton
                              size="sm"
                              variant="danger-ghost"
                              icon={Trash2}
                              label={`Gỡ quyền trên ${g.target_name ?? "đối tượng"}`}
                              onClick={() => setToDelete(g)}
                            />
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        ) : (
          <GrantForm
            key={mode === "new" ? "new" : mode.id}
            operator={operator}
            editing={mode === "new" ? null : mode}
            onDone={() => setMode("list")}
          />
        )}
      </div>
      <ConfirmDialog
        open={toDelete !== null}
        onOpenChange={(o) => {
          if (!o) setToDelete(null);
        }}
        title="Gỡ quyền này?"
        confirmLabel="Gỡ quyền"
        onConfirm={async () => {
          if (!toDelete) return;
          await del.mutateAsync(toDelete.id);
          toast.notify({ tone: "success", title: "Đã gỡ quyền", description: `${operator.name} đã bị đăng xuất để áp dụng thay đổi.` });
        }}
      >
        <p>
          {operator.name} sẽ mất quyền trên {toDelete?.target_kind === "group" ? "nhóm" : "profile"}{" "}
          <strong>{toDelete?.target_name}</strong>.
        </p>
        <p className="muted small">{SIGN_OUT_NOTE}</p>
      </ConfirmDialog>
    </Modal>
  );
}

// --- page --------------------------------------------------------------------------

type Pending =
  | { kind: "role"; op: Operator; role: Role }
  | { kind: "disable"; op: Operator; disabled: boolean }
  | { kind: "delete"; op: Operator };

function MaxRuntimesCell({
  operator,
  disabled,
  onSave,
}: {
  operator: Operator;
  disabled: boolean;
  onSave: (val: number) => Promise<void>;
}) {
  const [draft, setDraft] = useState(String(operator.max_runtimes));
  const parsed = Number(draft);
  const valid = Number.isInteger(parsed) && parsed >= 1 && parsed <= 200;
  const dirty = valid && parsed !== operator.max_runtimes;
  return (
    <form
      style={{ display: "inline-flex", alignItems: "center", gap: "6px" }}
      onSubmit={(e) => {
        e.preventDefault();
        if (dirty && !disabled) void onSave(parsed);
      }}
    >
      <input
        type="number"
        min={1}
        max={200}
        className="input input--sm num"
        style={{ width: "68px" }}
        aria-label={`Giới hạn mở cùng lúc của ${operator.name}`}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
      />
      {dirty && (
        <Button type="submit" size="sm" variant="secondary" disabled={disabled}>
          Lưu
        </Button>
      )}
    </form>
  );
}

export function OperatorsPage() {
  const me = useCurrentUser();
  const operators = useOperators();
  const patch = usePatchOperator();
  const remove = useDeleteOperator();
  const toast = useToast();
  const [creating, setCreating] = useState(false);
  const [grantsFor, setGrantsFor] = useState<Operator | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);

  const items = useMemo(() => (operators.data ?? []).filter(isAdminOperator), [operators.data]);

  return (
    <>
      <PageHeader
        title="Nhân sự & quyền"
        count={operators.data ? items.length : null}
        countLabel="tài khoản"
        subtitle={operators.data ? `${items.filter((o) => o.disabled).length} đã khóa` : undefined}
        hideCreate
        actions={
          <Button variant="primary" icon={UserPlus} onClick={() => setCreating(true)}>
            Thêm nhân sự
          </Button>
        }
      />
      <div className="page">
      <p className="notice">
        <Lock className="notice__icon" aria-hidden />
        <span>
          <strong>Đổi vai trò, khóa tài khoản hoặc đổi quyền sẽ đăng xuất người đó ngay.</strong> Họ đăng nhập lại để nhận quyền mới.
        </span>
      </p>

      {operators.isError ? (
        <ErrorState error={operators.error} onRetry={() => void operators.refetch()} title="Không tải được danh sách nhân sự" />
      ) : (
        <section className="table-card">
        <div className="ptable-wrap" role="region" aria-label="Danh sách nhân sự" tabIndex={0}>
          <table className="ptable ptable--operators" aria-busy={operators.isFetching}>
            <thead>
              <tr>
                <th scope="col">Nhân sự</th>
                <th scope="col">Vai trò</th>
                <th scope="col">Mở cùng lúc</th>
                <th scope="col">Xác thực hai lớp</th>
                <th scope="col">Trạng thái</th>
                <th scope="col">Tạo lúc</th>
                <th scope="col" className="col-actions">
                  Thao tác
                </th>
              </tr>
            </thead>
            <tbody>
              {operators.isPending &&
                Array.from({ length: 5 }, (_, i) => (
                  <tr key={i} aria-hidden className="row-skeleton">
                    {Array.from({ length: 7 }, (_, j) => (
                      <td key={j}>
                        <Skeleton width={`${50 + (((i + j) * 9) % 40)}%`} />
                      </td>
                    ))}
                  </tr>
                ))}
              {!operators.isPending && items.length === 0 && (
                <tr>
                  <td colSpan={7} className="table-empty-cell">
                    <EmptyState
                      icon={UsersRound}
                      title="Chưa có nhân sự"
                      compact
                      action={
                        <Button icon={UserPlus} onClick={() => setCreating(true)}>
                          Thêm nhân sự
                        </Button>
                      }
                    >
                      Thêm nhân viên rồi giao profile hoặc cấp quyền theo nhóm.
                    </EmptyState>
                  </td>
                </tr>
              )}
              {items.map((op) => {
                const self = op.id === me.operator.id;
                return (
                  <tr key={op.id} className={cx("prow", op.disabled && "is-dim")}>
                    <td>
                      <span className="person">
                        <Avatar name={op.name} size="sm" />
                        <span className="cell-2">
                          <span className="person__name strong">
                            {op.name} {self && <Badge tone="info" className="badge--compact">Bạn</Badge>}
                          </span>
                          <span className="cell-sub mono">{op.email}</span>
                        </span>
                      </span>
                    </td>
                    <td>
                      {self ? (
                        <span title="Không đổi vai trò của chính bạn">{ROLE_LABEL[op.role]}</span>
                      ) : (
                        <Select<Role>
                          size="sm"
                          ariaLabel={`Vai trò của ${op.name}`}
                          value={op.role}
                          onValueChange={(role) => {
                            if (role !== op.role) setPending({ kind: "role", op, role });
                          }}
                          options={[
                            { value: "staff", label: ROLE_LABEL.staff },
                            { value: "admin", label: ROLE_LABEL.admin },
                          ]}
                          disabled={op.disabled}
                        />
                      )}
                    </td>
                    <td>
                      <MaxRuntimesCell
                        operator={op}
                        disabled={patch.isPending}
                        onSave={async (val) => {
                          try {
                            await patch.mutateAsync({ id: op.id, body: { max_runtimes: val } });
                            toast.notify({
                              tone: "success",
                              title: "Đã cập nhật giới hạn mở cùng lúc",
                              description: `${op.name}: tối đa ${val} profile`,
                            });
                          } catch (e) {
                            toast.notify({ tone: "danger", title: "Không cập nhật được giới hạn", description: errorMessage(e) });
                          }
                        }}
                      />
                    </td>
                    <td>
                      {op.mfa_enabled ? (
                        <Badge tone="success" icon={ShieldCheck}>
                          Đã bật
                        </Badge>
                      ) : op.mfa_required ? (
                        <Badge tone="warning">Bắt buộc, chưa bật</Badge>
                      ) : (
                        <span className="muted">Chưa bật</span>
                      )}
                    </td>
                    <td>
                      {op.disabled ? (
                        <Badge tone="danger" icon={Lock}>
                          Đã khóa
                        </Badge>
                      ) : (
                        <Badge tone="success" icon={LockOpen}>
                          Hoạt động
                        </Badge>
                      )}
                    </td>
                    <td className="small">{formatDateTime(op.created_at)}</td>
                    <td className="col-actions">
                      <span className="row-actions">
                        <Button size="sm" variant="secondary" icon={KeyRound} onClick={() => setGrantsFor(op)}>
                          Quyền
                        </Button>
                        {self ? (
                          <span className="muted small">Tài khoản đang dùng</span>
                        ) : (
                          <>
                            {op.disabled ? (
                              <Button
                                size="sm"
                                variant="ghost"
                                icon={LockOpen}
                                onClick={() => setPending({ kind: "disable", op, disabled: false })}
                              >
                                Mở khóa
                              </Button>
                            ) : (
                              <Button
                                size="sm"
                                variant="danger-ghost"
                                icon={Lock}
                                onClick={() => setPending({ kind: "disable", op, disabled: true })}
                              >
                                Khóa
                              </Button>
                            )}
                            <Button
                              size="sm"
                              variant="danger-ghost"
                              icon={Trash2}
                              onClick={() => setPending({ kind: "delete", op })}
                            >
                              Xóa
                            </Button>
                          </>
                        )}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        </section>
      )}

      <CreateOperatorDialog open={creating} onOpenChange={setCreating} />
      {grantsFor && <GrantsDialog operator={grantsFor} onClose={() => setGrantsFor(null)} />}
      <ConfirmDialog
        open={pending !== null}
        onOpenChange={(o) => {
          if (!o) setPending(null);
        }}
        title={
          pending?.kind === "role"
            ? `Đổi ${pending.op.name} thành ${ROLE_LABEL[pending.role]}?`
            : pending?.kind === "delete"
              ? `Xóa tài khoản ${pending.op.name}?`
              : pending?.kind === "disable" && pending.disabled
                ? `Khóa tài khoản ${pending.op.name}?`
                : `Mở khóa ${pending?.op.name ?? ""}?`
        }
        confirmLabel={
          pending?.kind === "role"
            ? "Đổi vai trò"
            : pending?.kind === "delete"
              ? "Xóa tài khoản"
              : pending?.kind === "disable" && pending.disabled
                ? "Khóa tài khoản"
                : "Mở khóa"
        }
        danger={pending?.kind === "disable" ? pending.disabled : true}
        onConfirm={async () => {
          if (!pending) return;
          if (pending.kind === "role") {
            await patch.mutateAsync({ id: pending.op.id, body: { role: pending.role } });
            toast.notify({ tone: "success", title: "Đã đổi vai trò", description: `${pending.op.name}: ${ROLE_LABEL[pending.role]}` });
          } else if (pending.kind === "delete") {
            await remove.mutateAsync(pending.op.id);
            toast.notify({
              tone: "success",
              title: "Đã xóa tài khoản",
              description: `${pending.op.name} (${pending.op.email})`,
            });
          } else {
            await patch.mutateAsync({ id: pending.op.id, body: { disabled: pending.disabled } });
            toast.notify({
              tone: "success",
              title: pending.disabled ? "Đã khóa tài khoản" : "Đã mở khóa tài khoản",
              description: pending.op.name,
            });
          }
        }}
      >
        {pending?.kind === "role" && (
          <p>
            {pending.role === "admin"
              ? "Quản trị viên có mọi quyền và phải bật xác thực hai lớp ở lần đăng nhập sau."
              : "Nhân viên chỉ thấy profile được giao hoặc được cấp quyền."}
          </p>
        )}
        {pending?.kind === "delete" && (
          <>
            <p>
              Tài khoản <strong>{pending.op.name}</strong> (<span className="mono">{pending.op.email}</span>) sẽ bị xóa vĩnh viễn và không thể hoàn tác.
            </p>
            <p className="muted small">
              Mọi phiên đăng nhập, quyền được cấp và token máy chạy của tài khoản này sẽ bị thu hồi ngay. Các profile đang giao cho người này sẽ chuyển về trạng thái chưa giao; lịch sử hoạt động vẫn được giữ lại.
            </p>
          </>
        )}
        {pending?.kind === "disable" && pending.disabled && <p>Người này không đăng nhập được cho tới khi được mở khóa.</p>}
        {pending?.kind === "disable" && !pending.disabled && <p>Người này đăng nhập lại được bằng mật khẩu cũ.</p>}
        {(pending?.kind === "role" || (pending?.kind === "disable" && pending.disabled)) && (
          <p className="muted small">{SIGN_OUT_NOTE}</p>
        )}
      </ConfirmDialog>
      </div>
    </>
  );
}
