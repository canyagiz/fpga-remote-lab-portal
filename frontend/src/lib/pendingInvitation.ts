/**
 * Carries an invitation token from the /invite page to the registration
 * form.
 *
 * sessionStorage rather than React state or a context: the two are on
 * different routes, the register form is opened from a global dialog that
 * knows nothing about the invite page, and a reload between arriving at
 * the link and finishing the form must not silently drop the enrolment.
 * It is cleared as soon as it has been used (or the tab closes), so a
 * stale token can never attach itself to an unrelated registration later.
 */
const KEY = "pending_invitation_token";

export function setPendingInvitation(token: string): void {
  try {
    sessionStorage.setItem(KEY, token);
  } catch {
    // Private-browsing modes can refuse storage. Losing the automatic
    // enrolment is acceptable; breaking registration is not.
  }
}

/** Read without consuming - a failed registration attempt (taken
 *  username, weak password) must not also cost the person their
 *  enrolment when they correct it and try again. */
export function getPendingInvitation(): string | null {
  try {
    return sessionStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function clearPendingInvitation(): void {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    // Nothing to do - see setPendingInvitation.
  }
}
