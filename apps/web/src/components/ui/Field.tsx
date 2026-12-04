import type {
  InputHTMLAttributes,
  ReactNode,
  SelectHTMLAttributes,
  TextareaHTMLAttributes,
} from "react";
import { useId } from "react";

import { cn } from "@/helpers/cn";

const CONTROL_CLASSES =
  "w-full rounded-control border-[1.5px] border-line bg-surface px-3.5 py-[13px] text-[15px] " +
  "text-ink placeholder:text-disabled-soft transition-colors " +
  "focus:border-brand focus:outline-none focus:shadow-focus " +
  "disabled:bg-page disabled:text-disabled " +
  "aria-[invalid=true]:border-danger aria-[invalid=true]:bg-danger-bg";

/**
 * Texto de error bajo un campo o un grupo. Sin `role="alert"`: tras un envio fallido lo
 * anuncia una sola vez `FormErrorSummary`; con un `alert` por campo, el lector de
 * pantalla leia todos los errores de golpe. El campo lo enlaza con `aria-describedby`.
 */
export function FieldError({ id, children }: { id?: string; children: ReactNode }) {
  return (
    <p id={id} className="text-help font-medium text-danger">
      {children}
    </p>
  );
}

/** Lo que lee el lector de pantalla al llegar al campo: el error o, si no hay, la ayuda. */
function describedBy(id: string, error?: string, hint?: ReactNode): string | undefined {
  if (error) return `${id}-error`;
  return hint ? `${id}-hint` : undefined;
}

interface FieldShellProps {
  label: string;
  htmlFor: string;
  error?: string;
  hint?: ReactNode;
  required?: boolean;
  children: ReactNode;
}

function FieldShell({ label, htmlFor, error, hint, required, children }: FieldShellProps) {
  return (
    <div className="space-y-1.5">
      <label htmlFor={htmlFor} className="block text-[15px] font-semibold text-ink">
        {label}
        {/* El asterisco es visual: el `required` del control ya dice "obligatorio". */}
        {required && (
          <span aria-hidden className="ml-0.5 text-danger">
            *
          </span>
        )}
      </label>
      {children}
      {/* La ayuda va bajo el campo, nunca dentro del placeholder, y se oculta
          cuando hay error para no competir por la atencion. */}
      {error ? (
        <FieldError id={`${htmlFor}-error`}>{error}</FieldError>
      ) : (
        hint && (
          <p id={`${htmlFor}-hint`} className="text-help text-muted">
            {hint}
          </p>
        )
      )}
    </div>
  );
}

export interface TextFieldProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "id"> {
  label: string;
  error?: string;
  hint?: ReactNode;
  /** Clave con la que `FormErrorSummary` encuentra el campo para llevar el foco. */
  fieldKey?: string;
  /** Control posicionado al final del input (p. ej. el boton de mostrar contrasena). */
  trailing?: ReactNode;
}

export function TextField({
  label,
  error,
  hint,
  className,
  required,
  fieldKey,
  trailing,
  ...rest
}: TextFieldProps) {
  const id = useId();
  const input = (
    <input
      {...rest}
      id={id}
      data-field={fieldKey}
      required={required}
      aria-invalid={error ? true : undefined}
      aria-describedby={describedBy(id, error, hint)}
      className={cn(CONTROL_CLASSES, trailing && "pr-12", className)}
    />
  );
  return (
    <FieldShell label={label} htmlFor={id} error={error} hint={hint} required={required}>
      {trailing ? (
        <div className="relative">
          {input}
          <div className="absolute inset-y-0 right-0 flex items-center pr-2">{trailing}</div>
        </div>
      ) : (
        input
      )}
    </FieldShell>
  );
}

export interface TextAreaFieldProps
  extends Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "id"> {
  label: string;
  error?: string;
  hint?: ReactNode;
  fieldKey?: string;
}

export function TextAreaField({
  label,
  error,
  hint,
  className,
  required,
  fieldKey,
  ...rest
}: TextAreaFieldProps) {
  const id = useId();
  return (
    <FieldShell label={label} htmlFor={id} error={error} hint={hint} required={required}>
      <textarea
        {...rest}
        id={id}
        data-field={fieldKey}
        required={required}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy(id, error, hint)}
        className={cn(CONTROL_CLASSES, "min-h-32 resize-y", className)}
      />
    </FieldShell>
  );
}

export interface SelectFieldProps extends Omit<SelectHTMLAttributes<HTMLSelectElement>, "id"> {
  label: string;
  error?: string;
  hint?: ReactNode;
  fieldKey?: string;
}

export function SelectField({
  label,
  error,
  hint,
  className,
  required,
  fieldKey,
  children,
  ...rest
}: SelectFieldProps) {
  const id = useId();
  return (
    <FieldShell label={label} htmlFor={id} error={error} hint={hint} required={required}>
      <select
        {...rest}
        id={id}
        data-field={fieldKey}
        required={required}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy(id, error, hint)}
        className={cn(CONTROL_CLASSES, className)}
      >
        {children}
      </select>
    </FieldShell>
  );
}

export interface CheckboxFieldProps
  extends Omit<InputHTMLAttributes<HTMLInputElement>, "id" | "type"> {
  label: ReactNode;
  error?: string;
  fieldKey?: string;
}

export function CheckboxField({
  label,
  error,
  className,
  fieldKey,
  ...rest
}: CheckboxFieldProps) {
  const id = useId();
  return (
    <div className="space-y-1.5">
      <div className="flex items-start gap-3">
        <input
          {...rest}
          type="checkbox"
          id={id}
          data-field={fieldKey}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${id}-error` : undefined}
          // `accent-color` deja que el navegador pinte la marca con el azul de
          // marca conservando su propio control nativo, que es el accesible.
          className={cn(
            "mt-0.5 size-5 shrink-0 cursor-pointer rounded accent-brand",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand",
            "focus-visible:ring-offset-2",
            className,
          )}
        />
        <label htmlFor={id} className="cursor-pointer text-[14.5px] leading-relaxed text-ink">
          {label}
        </label>
      </div>
      {error && <FieldError id={`${id}-error`}>{error}</FieldError>}
    </div>
  );
}
