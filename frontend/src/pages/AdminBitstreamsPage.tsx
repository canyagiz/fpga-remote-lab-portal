import AdminNav from "../components/AdminNav";
import BitstreamPanel from "../components/BitstreamPanel";

export default function AdminBitstreamsPage() {
  return (
    <main className="mx-auto max-w-7xl px-6 py-8">
      <AdminNav />
      <h2 className="mb-1 text-lg font-semibold">Bitstream archive</h2>
      <p className="mb-4 text-sm text-muted-foreground">
        Every file a user programmed onto a board in Lab mode, kept with its hash so a session's contents
        stay answerable after the FPGA has been reconfigured or powered down.
      </p>
      <BitstreamPanel scope="admin" />
    </main>
  );
}
