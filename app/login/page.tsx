import { ThemeSwitch } from "@/components/ThemeSwitch";
import { GoogleSignIn } from "@/components/GoogleSignIn";
import Link from "next/link";
import { redirect } from "next/navigation";
import { ArrowLeft, ArrowRight } from "lucide-react";
import { currentWorker } from "@/lib/account";
import { AccessPortrait, PasswordField } from "@/components/Account";
import { Brand } from "@/components/Brand";

const errors: Record<string, string> = {
  google: "Google sign-in is unavailable. Use email and password to continue.",
  fields: "Check your details and try again.",
  exists: "An account already uses this email. Choose Log in.",
  credentials: "Check your email and password and try again.",
  service: "Sign-in is temporarily unavailable. Please try again.",
};
export default async function Login(props: {
  searchParams: Promise<{ mode?: string; error?: string }>;
}) {
  const searchParams = await props.searchParams;
  const staff = searchParams.mode === "admin";
  if (await currentWorker()) redirect(process.env.NEXT_PUBLIC_BACKEND_URL ? "/admin" : "/app");
  const signup = searchParams.mode === "signup";
  const mode = signup ? "signup" : staff ? "admin" : "login";
  const google = process.env.GOOGLE_CLIENT_ID?.trim();
  return (
    <main className="space-shell ka-access">
      <header className="space-header">
        <Link href="/" className="space-brand" aria-label="Kaarya AI home">
          <Brand />
        </Link>
        <div>
          <ThemeSwitch />
          <Link href="/" className="space-link">
            <ArrowLeft size={17} />
            Home
          </Link>
        </div>
      </header>
      <div className="ka-gate">
        <AccessPortrait />
        <section className="ka-login">
          <nav aria-label="Account access">
            {[
              ["login", "Log in"],
              ["signup", "Sign up"],
              ...(process.env.NEXT_PUBLIC_BACKEND_URL ? [["admin","Admin"]] : []),
            ].map(([id, label]) => (
              <Link
                key={id}
                href={"/login?mode=" + id}
                aria-current={mode === id ? "page" : undefined}
              >
                {label}
              </Link>
            ))}
          </nav>
          <h1>{signup ? "Create your account" : staff ? "Team console" : "Welcome back"}</h1>
          <p>
            {signup
              ? "Choose your profession and companion next."
              : staff ? "Assign work and check your team’s submissions." : "Log in to continue your work."}
          </p>
          {searchParams.error && (
            <p role="alert">
              {Object.hasOwn(errors, searchParams.error)
                ? errors[searchParams.error]
                : errors.fields}
            </p>
          )}
          {google && (
            <>
              <div className="ka-google">
                <GoogleSignIn id={google} />
              </div>
              <div className="ka-divider">or use email</div>
            </>
          )}
          <form action="/api/account" method="post" key={mode}>
            <input type="hidden" name="mode" value={mode} />
            {signup && (
              <label>
                Your name
                <input
                  autoComplete="name"
                  name="name"
                  required
                  maxLength={80}
                />
              </label>
            )}
            <label>
              Email address
              <input
                name="email"
                type="email"
                autoComplete="email"
                required
                maxLength={254}
              />
            </label>
            <PasswordField signup={signup} />
            <button className="space-action">
              {signup ? "Create account" : staff ? "Open console" : "Log in"}
              <ArrowRight size={18} />
            </button>
          </form>
          {!staff && process.env.KARYA_DEMO_MODE !== "false" && <form action="/api/account" method="post" className="ka-guest">
            <input type="hidden" name="mode" value="guest" />
            <button>
              Try it now as a guest <ArrowRight size={16} />
            </button>
          </form>}
        </section>
      </div>
    </main>
  );
}
