import { redirect } from "next/navigation";
import { currentWorker } from "@/lib/account";
import Console from "./Console";
import "./console.css";

export default async function AdminPage() {
  const user = await currentWorker();
  if (!user) redirect("/login?mode=admin");
  if (user.guest) redirect("/app");
  return <Console />;
}
