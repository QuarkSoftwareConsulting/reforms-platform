"use client";

import { useLocale, useTranslations } from "next-intl";
import { useState, type FormEvent } from "react";

import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Card, Tag } from "@/components/ui/Card";
import { SelectField, TextField } from "@/components/ui/Field";
import { Modal } from "@/components/ui/Modal";
import {
  ACCESS_TOKEN_EXPIRY_DAYS,
  ACCESS_TOKEN_NAME_MAX,
  DEFAULT_ACCESS_TOKEN_EXPIRY_DAYS,
  accessTokenStatus,
  claudeMcpAddCommand,
  type AccessTokenStatus,
} from "@/helpers/accessTokens";
import { formatDate, formatDateTime } from "@/helpers/date";
import { useAccessTokens, type AccessTokensState } from "@/hooks/useAccessTokens";
import { mcpUrl } from "@/services/api";
import type { AccessToken, CreatedAccessToken, Locale } from "@/types/api";

const STATUS_TONE: Record<AccessTokenStatus, "trade" | "neutral" | "accent"> = {
  active: "trade",
  expired: "neutral",
  revoked: "accent",
};

/**
 * Tokens personales para conectar un asistente IA (Claude Code, Cursor...) al servidor
 * MCP. Cada admin ve y revoca solo los suyos; el secreto se ensena una unica vez.
 */
export function AdminAccessTokens() {
  const t = useTranslations("admin.accessTokens");
  const tCommon = useTranslations("common");
  const tokens = useAccessTokens();
  const [revokeTarget, setRevokeTarget] = useState<AccessToken | null>(null);

  async function confirmRevoke(): Promise<void> {
    if (!revokeTarget) return;
    await tokens.revoke(revokeTarget.id);
    // Tambien si falla: el motivo queda en el aviso de arriba.
    setRevokeTarget(null);
  }

  return (
    <div className="space-y-6">
      <div className="space-y-2">
        <p className="text-sm text-secondary">{t("intro")}</p>
        <Alert tone="warning">{t("privacyNote")}</Alert>
      </div>
      {tokens.error && <Alert tone="error">{tokens.error}</Alert>}

      {tokens.created && (
        <CreatedSecret created={tokens.created} onDismiss={tokens.dismissCreated} />
      )}

      <NewTokenForm tokens={tokens} />

      <section className="space-y-3">
        <h2 className="text-card-title font-bold text-ink">{t("listTitle")}</h2>
        {tokens.loading ? (
          <p className="text-help text-muted">{tCommon("loading")}</p>
        ) : tokens.items.length === 0 ? (
          <p className="text-help text-muted">{t("empty")}</p>
        ) : (
          <TokenTable
            items={tokens.items}
            revoking={tokens.revoking}
            onRevoke={(token) => setRevokeTarget(token)}
          />
        )}
      </section>

      <Modal
        open={revokeTarget !== null}
        title={revokeTarget ? t("confirmTitle", { name: revokeTarget.name }) : ""}
        onClose={() => setRevokeTarget(null)}
        dismissible={tokens.revoking === null}
        actions={
          <>
            <Button
              type="button"
              variant="secondary"
              disabled={tokens.revoking !== null}
              onClick={() => setRevokeTarget(null)}
            >
              {tCommon("cancel")}
            </Button>
            <Button
              type="button"
              variant="danger"
              loading={tokens.revoking !== null}
              onClick={() => void confirmRevoke()}
            >
              {t("confirm")}
            </Button>
          </>
        }
      >
        <p>{t("confirmBody")}</p>
      </Modal>
    </div>
  );
}

function NewTokenForm({ tokens }: { tokens: AccessTokensState }) {
  const t = useTranslations("admin.accessTokens");
  const [name, setName] = useState("");
  const [days, setDays] = useState<number>(DEFAULT_ACCESS_TOKEN_EXPIRY_DAYS);
  const [nameError, setNameError] = useState<string | undefined>(undefined);

  async function submit(event: FormEvent): Promise<void> {
    event.preventDefault();
    const trimmed = name.trim();
    // Mismas reglas que el API, para no gastar una peticion en un nombre que rechazaria.
    if (!trimmed) {
      setNameError(t("nameRequired"));
      return;
    }
    if (trimmed.length > ACCESS_TOKEN_NAME_MAX) {
      setNameError(t("nameTooLong", { max: ACCESS_TOKEN_NAME_MAX }));
      return;
    }
    setNameError(undefined);
    if (await tokens.create(trimmed, days)) {
      setName("");
      setDays(DEFAULT_ACCESS_TOKEN_EXPIRY_DAYS);
    }
  }

  return (
    <Card>
      <form className="space-y-4" onSubmit={(event) => void submit(event)} noValidate>
        <h2 className="text-card-title font-bold text-ink">{t("createTitle")}</h2>
        <div className="grid gap-4 sm:grid-cols-2">
          <TextField
            label={t("nameLabel")}
            hint={t("nameHint")}
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={ACCESS_TOKEN_NAME_MAX}
            error={nameError}
            required
          />
          <SelectField
            label={t("expiryLabel")}
            value={String(days)}
            onChange={(event) => setDays(Number(event.target.value))}
          >
            {ACCESS_TOKEN_EXPIRY_DAYS.map((option) => (
              <option key={option} value={option}>
                {t("expiryOption", { days: option })}
              </option>
            ))}
          </SelectField>
        </div>
        <Button type="submit" loading={tokens.creating}>
          {t("create")}
        </Button>
      </form>
    </Card>
  );
}

function CreatedSecret({
  created,
  onDismiss,
}: {
  created: CreatedAccessToken;
  onDismiss: () => void;
}) {
  const t = useTranslations("admin.accessTokens");
  const command = claudeMcpAddCommand(mcpUrl, created.secret);
  return (
    <Card className="space-y-4 border-brand">
      <div className="space-y-1">
        <h2 className="text-card-title font-bold text-ink">
          {t("secretTitle", { name: created.token.name })}
        </h2>
        <Alert tone="warning">{t("secretWarning")}</Alert>
      </div>
      <CopyableValue label={t("secretLabel")} value={created.secret} />

      <div className="space-y-3">
        <h3 className="text-[15px] font-semibold text-ink">{t("howToTitle")}</h3>
        <CopyableValue label={t("howToUrl")} value={mcpUrl} />
        <CopyableValue label={t("howToCommand")} value={command} />
        <p className="text-sm text-secondary">{t("howToOther")}</p>
      </div>

      <Button type="button" variant="secondary" size="sm" onClick={onDismiss}>
        {t("dismiss")}
      </Button>
    </Card>
  );
}

function CopyableValue({ label, value }: { label: string; value: string }) {
  const t = useTranslations("admin.accessTokens");
  const [copied, setCopied] = useState(false);

  async function copy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
    } catch {
      // Sin permiso de portapapeles el valor sigue visible y seleccionable.
      setCopied(false);
    }
  }

  return (
    <div className="space-y-1.5">
      <p className="text-sm font-semibold text-ink">{label}</p>
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
        <code className="block flex-1 select-all break-all rounded-control border border-line bg-page px-3 py-2 text-sm text-ink">
          {value}
        </code>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          aria-label={t("copyLabel", { label })}
          onClick={() => void copy()}
        >
          {copied ? t("copied") : t("copy")}
        </Button>
      </div>
    </div>
  );
}

function TokenTable({
  items,
  revoking,
  onRevoke,
}: {
  items: AccessToken[];
  revoking: string | null;
  onRevoke: (token: AccessToken) => void;
}) {
  const t = useTranslations("admin.accessTokens");
  const locale = useLocale() as Locale;
  const now = Date.now();
  return (
    <div className="overflow-x-auto rounded-card border border-line bg-surface">
      <table className="w-full text-left text-sm">
        <thead className="border-b border-line text-secondary">
          <tr>
            <th scope="col" className="px-4 py-3 font-semibold">{t("columns.name")}</th>
            <th scope="col" className="px-4 py-3 font-semibold">{t("columns.prefix")}</th>
            <th scope="col" className="px-4 py-3 font-semibold">{t("columns.created")}</th>
            <th scope="col" className="px-4 py-3 font-semibold">{t("columns.expires")}</th>
            <th scope="col" className="px-4 py-3 font-semibold">{t("columns.lastUsed")}</th>
            <th scope="col" className="px-4 py-3 font-semibold">{t("columns.status")}</th>
            <th scope="col" className="px-4 py-3 font-semibold">
              <span className="sr-only">{t("columns.actions")}</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {items.map((token) => {
            const status = accessTokenStatus(token, now);
            return (
              <tr key={token.id} className="border-b border-divider last:border-b-0">
                <td className="px-4 py-3 font-semibold text-ink">{token.name}</td>
                <td className="px-4 py-3">
                  <code className="text-secondary">{token.prefix}</code>
                </td>
                <td className="px-4 py-3 text-secondary">{formatDate(token.created_at, locale)}</td>
                <td className="px-4 py-3 text-secondary">{formatDate(token.expires_at, locale)}</td>
                <td className="px-4 py-3 text-secondary">
                  {token.last_used_at ? formatDateTime(token.last_used_at, locale) : t("never")}
                </td>
                <td className="px-4 py-3">
                  <Tag tone={STATUS_TONE[status]}>{t(`status.${status}`)}</Tag>
                </td>
                <td className="px-4 py-3 text-right">
                  {status === "active" && (
                    <Button
                      type="button"
                      variant="text"
                      size="sm"
                      disabled={revoking !== null}
                      aria-label={t("revokeLabel", { name: token.name })}
                      onClick={() => onRevoke(token)}
                    >
                      {t("revoke")}
                    </Button>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
