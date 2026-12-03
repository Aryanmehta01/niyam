import Link from "next/link";
import { Plate } from "@/components/system/Plate";

export default function NotFound() {
  return (
    <div className="wrap" style={{ paddingBlock: "clamp(40px, 8vw, 120px)", maxWidth: 760 }}>
      <Plate legend="404" serial="No such page">
        <h1 className="display" style={{ fontSize: "clamp(30px, 5vw, 56px)", textTransform: "uppercase" }}>
          Not found in the indexed record
        </h1>
        <p className="read" style={{ marginTop: 16, fontSize: 17, lineHeight: 1.5, color: "var(--ink-2)" }}>
          There is no page at this address. The question box is at{" "}
          <Link href="/ask" className="link">
            /ask
          </Link>
          .
        </p>
      </Plate>
    </div>
  );
}
