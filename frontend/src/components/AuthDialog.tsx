import { useNavigate } from "react-router-dom";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { useAuthDialog } from "../context/AuthDialogContext";
import LoginForm from "./LoginForm";
import RegisterForm from "./RegisterForm";

export default function AuthDialog() {
  const { mode, openLogin, openRegister, close } = useAuthDialog();
  const navigate = useNavigate();

  return (
    <Dialog open={mode !== null} onOpenChange={(open) => !open && close()}>
      {/* Scoped to just this dialog (not the app-wide --primary/--ring
          tokens) so the sign-in/register forms match the blue used
          elsewhere (navbar, board banners) without recoloring every
          other primary-colored button/link/focus-ring in the app. */}
      <DialogContent className="[--primary:#2563eb] [--ring:#2563eb]">
        {mode === "login" && (
          <LoginForm
            onSuccess={() => {
              close();
              navigate("/dashboard");
            }}
            onSwitchToRegister={openRegister}
          />
        )}
        {mode === "register" && (
          <RegisterForm
            onSwitchToLogin={openLogin}
            onSuccess={() => {
              // Verifying the emailed code now finishes registration
              // fully signed in, same as LoginForm's 2FA step above.
              close();
              navigate("/dashboard");
            }}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}
