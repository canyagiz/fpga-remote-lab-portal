import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import * as api from "../api/client";
import { InvitationInfo } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useAuthDialog } from "../context/AuthDialogContext";
import { useToast } from "../context/ToastContext";
import { setPendingInvitation } from "../lib/pendingInvitation";

/**
 * What someone sees when they open an invitation link.
 *
 * Three cases, and the page has to handle all of them without an account:
 * already signed in (one click to join), signed out with a link that
 * allows registration (register, and the enrolment rides along), and a
 * link that is expired, used up or switched off.
 */
export default function InvitePage() {
  const { token = "" } = useParams();
  const { user } = useAuth();
  const { openLogin, openRegister } = useAuthDialog();
  const { showError, showSuccess } = useToast();
  const navigate = useNavigate();

  const [info, setInfo] = useState<InvitationInfo | null>(null);
  const [joining, setJoining] = useState(false);

  useEffect(() => {
    api
      .getInvitationInfo(token)
      .then(setInfo)
      .catch(() => setInfo({ valid: false, reason: "This invitation link is not valid", group_name: null, allow_register: false, expires_at: null, remaining_uses: null }));
  }, [token]);

  async function handleJoin() {
    setJoining(true);
    try {
      const result = await api.acceptInvitation(token);
      showSuccess(result.message);
      navigate("/dashboard");
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Could not join that group");
    } finally {
      setJoining(false);
    }
  }

  function handleRegister() {
    // Stashed before the dialog opens: the form submits from a different
    // component and has no other way to learn about the link.
    setPendingInvitation(token);
    openRegister();
  }

  if (!info) return <main className="p-10 text-center text-sm text-muted-foreground">Loading…</main>;

  return (
    <main className="mx-auto max-w-lg px-6 py-16 text-center">
      {info.valid ? (
        <>
          <h1 className="text-2xl font-semibold">You have been invited</h1>
          <p className="mt-2 text-muted-foreground">
            This link enrols you in <strong className="text-foreground">{info.group_name}</strong> on the
            FPGA Remote Lab.
          </p>
          {(info.remaining_uses !== null || info.expires_at) && (
            <p className="mt-1 text-xs text-muted-foreground">
              {info.remaining_uses !== null && `${info.remaining_uses} place(s) left`}
              {info.remaining_uses !== null && info.expires_at && " · "}
              {info.expires_at && `expires ${new Date(`${info.expires_at}Z`).toLocaleString()}`}
            </p>
          )}

          <div className="mt-6 flex justify-center gap-3">
            {user ? (
              <Button onClick={handleJoin} disabled={joining}>
                {joining ? "Joining…" : `Join ${info.group_name}`}
              </Button>
            ) : (
              <>
                {info.allow_register && <Button onClick={handleRegister}>Create an account</Button>}
                <Button variant="outline" onClick={openLogin}>
                  I already have an account
                </Button>
              </>
            )}
          </div>
          {!user && !info.allow_register && (
            <p className="mt-3 text-xs text-muted-foreground">
              This link only adds existing accounts to the group - sign in to use it.
            </p>
          )}
        </>
      ) : (
        <>
          <h1 className="text-2xl font-semibold">This link is no longer usable</h1>
          <p className="mt-2 text-muted-foreground">{info.reason}</p>
          <p className="mt-1 text-sm text-muted-foreground">
            Ask whoever sent it for a new one - they can create another in seconds.
          </p>
          <Button className="mt-6" variant="outline" onClick={() => navigate("/")}>
            Back to the lab
          </Button>
        </>
      )}
    </main>
  );
}
