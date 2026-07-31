import { useState } from "react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useToast } from "../context/ToastContext";

// Design preview only - no hardware or reservation wired up yet (see the
// planning conversation). Once a capture card is physically installed on
// Arty's shuttle and the deployment/access-type work is done, the two
// buttons below get real handlers; until then this exists purely to get
// the layout in front of a supervisor and matches the old site's
// equivalent page (a file picker + Upload/Play Video + an output panel),
// restyled with this portal's own components instead of copied as-is.
export default function ArtyVideoExperimentPage() {
  const [fileName, setFileName] = useState<string | null>(null);
  const { showError } = useToast();

  function notReadyYet() {
    showError("This experiment's hardware isn't connected yet - you're looking at a design preview.");
  }

  return (
    <div className="mx-auto max-w-4xl px-6 py-8">
      <Link to="/dashboard" className="text-sm font-medium text-muted-foreground hover:text-foreground">
        ← Back to Dashboard
      </Link>

      <div className="mt-4 flex items-center gap-3">
        <img
          src="/labs/EduPow_Z7.png"
          alt=""
          className="h-14 w-14 rounded-md border border-border bg-white object-contain p-1"
        />
        <div>
          <h1 className="text-xl font-bold tracking-tight">Arty Z7 Video Experiment</h1>
          <p className="text-sm text-muted-foreground">Design preview - hardware not connected yet</p>
        </div>
      </div>

      <Card className="mt-6">
        <CardHeader>
          <CardTitle className="text-base">Binary for FPGA</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap items-center gap-3">
            <label className="cursor-pointer rounded-md border border-input bg-card px-3 py-1.5 text-sm font-medium hover:bg-secondary">
              Choose File
              <input
                type="file"
                className="hidden"
                onChange={(e) => setFileName(e.target.files?.[0]?.name ?? null)}
              />
            </label>
            <span className="text-sm text-muted-foreground">{fileName ?? "No file chosen"}</span>
          </div>
          <div className="flex flex-wrap gap-3">
            <Button className="bg-blue-600 hover:bg-blue-700" onClick={notReadyYet}>
              Upload binary &amp; start experiment
            </Button>
            <Button variant="outline" onClick={notReadyYet}>
              Play Video
            </Button>
          </div>
        </CardContent>
      </Card>

      <Card className="mt-6 overflow-hidden">
        <CardContent className="flex min-h-[360px] items-center justify-center bg-black p-8">
          <p className="text-center text-lg font-semibold text-red-500">
            Please perform an experiment to get an output image
          </p>
        </CardContent>
      </Card>
    </div>
  );
}
