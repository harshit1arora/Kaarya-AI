import { CompanionPreview } from "@/components/CompanionPreview";
import { FloatingNav } from "@/components/FloatingNav";
import { ProductGuide } from "@/components/ProductGuide";
export default async function Home() {
  return (
    <>
      <div id="page-top" tabIndex={-1} />
      <FloatingNav />
      <main className="public-home">
        <CompanionPreview guestEnabled={process.env.KARYA_DEMO_MODE !== "false"} />
        <ProductGuide />
      </main>
    </>
  );
}
