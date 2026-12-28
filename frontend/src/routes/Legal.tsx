// The privacy policy and the terms of use. Public pages: they are read before
// anyone signs up, and Google checks the privacy policy of every app that asks
// for Drive access.
//
// The facts that vary by deployment (who runs it, how to reach them, which
// outside services receive data) come from /api/legal, which reads the running
// configuration. The rest describes what the code does, so a change to the code
// that changes a promise here has to change this page too.

import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { legalFacts, type LegalFacts } from "../api";
import { ThemeToggle } from "../components/AppShell";
import { Skeleton, Wordmark } from "../components/ui";

const UPDATED = "28 December 2026";

function useFacts(): LegalFacts | null | undefined {
  // undefined while loading, null if the API could not be reached.
  const [facts, setFacts] = useState<LegalFacts | null | undefined>(undefined);
  useEffect(() => {
    legalFacts().then(setFacts, () => setFacts(null));
  }, []);
  return facts;
}

function contactOf(facts: LegalFacts | null | undefined): string {
  return facts?.contact_email || __CONTACT_EMAIL__ || "";
}

function Page({ title, children }: { title: string; children: ReactNode }) {
  useEffect(() => {
    document.title = `${title} · ${__APP_NAME__}`;
  }, [title]);
  return (
    <div className="min-h-full">
      <header className="mx-auto flex max-w-3xl items-center justify-between px-5 py-6 sm:px-8">
        <Link to="/" className="rounded-md" aria-label={`${__APP_NAME__}, home`}>
          <Wordmark />
        </Link>
        <ThemeToggle />
      </header>
      <main className="mx-auto max-w-3xl px-5 pb-20 sm:px-8">
        <h1 className="display text-3xl sm:text-4xl">{title}</h1>
        <p className="mt-2 text-sm text-muted">Last updated {UPDATED}</p>
        <div className="legal mt-8 space-y-8 text-[15px] leading-relaxed text-body">{children}</div>
        <nav className="mt-14 flex flex-wrap gap-5 border-t border-line/10 pt-6 text-sm text-muted">
          <Link to="/privacy" className="underline decoration-line/30 underline-offset-[3px] hover:text-strong">
            Privacy policy
          </Link>
          <Link to="/terms" className="underline decoration-line/30 underline-offset-[3px] hover:text-strong">
            Terms of use
          </Link>
          <Link to="/" className="underline decoration-line/30 underline-offset-[3px] hover:text-strong">
            Home
          </Link>
        </nav>
      </main>
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <h2 className="text-lg font-semibold text-strong">{title}</h2>
      {children}
    </section>
  );
}

function List({ children }: { children: ReactNode }) {
  return <ul className="list-disc space-y-1.5 pl-5 marker:text-muted">{children}</ul>;
}

function Contact({ facts }: { facts: LegalFacts | null | undefined }) {
  const email = contactOf(facts);
  if (facts === undefined) return <Skeleton className="inline-block h-4 w-40 align-middle" />;
  return email ? (
    <a href={`mailto:${email}`} className="font-medium text-strong underline decoration-line/30 underline-offset-[3px]">
      {email}
    </a>
  ) : (
    <span>the contact address shown on the home page</span>
  );
}

function operatorOf(facts: LegalFacts | null | undefined): string {
  return facts?.operator || `the people who run ${__APP_NAME__}`;
}

export function Privacy() {
  const facts = useFacts();
  const processors = facts?.processors ?? [];
  const backupDays = facts?.backup_days ?? 30;
  const traceMinutes = facts?.trace_minutes ?? 60;

  return (
    <Page title="Privacy policy">
      <p>
        {__APP_NAME__} lets you ask questions about your own documents. This page says what it keeps about you,
        who else sees any of it, how long it is kept, and how to delete it. It is written to be read, not
        skimmed past.
      </p>

      <Section title="Who is responsible">
        <p>
          This site is run by {operatorOf(facts)}
          {facts?.country ? `, based in ${facts.country}` : ""}. For anything about your data, write to{" "}
          <Contact facts={facts} />.
        </p>
      </Section>

      <Section title="What is kept">
        <List>
          <li>
            <strong>Your account:</strong> your email address, your password as a one-way hash (argon2, so nobody,
            us included, can read it back), when you signed up and last signed in.
          </li>
          <li>
            <strong>Your documents:</strong> the files you upload or import, the text read from them, and the search
            index and knowledge graph built from that text. Each account's documents are kept apart from every
            other account's.
          </li>
          <li>
            <strong>Your conversations:</strong> your questions, the answers and the sources they cite, and the
            assistant's working memory of each conversation, so a follow-up question makes sense.
          </li>
          <li>
            <strong>Usage:</strong> how many questions you asked and how much model text they used, to apply the
            limits shown on your account page.
          </li>
          <li>
            <strong>Signed-in devices:</strong> the browser and IP address each sign-in came from, so you can see
            your sessions and end any you don't recognise.
          </li>
          <li>
            <strong>Your own AI provider key</strong>, if you add one: stored encrypted, and used only for your
            questions.
          </li>
          <li>
            <strong>Connected apps</strong> (Claude, ChatGPT and others you connect): which app you connected and
            the access it holds. Their tokens are stored as hashes.
          </li>
          <li>
            <strong>Run details:</strong> the step-by-step record the inspector shows for a question, kept for{" "}
            {traceMinutes} minutes.
          </li>
          <li>
            <strong>Server logs:</strong> technical events such as sign-ins and errors, with IP addresses. They are
            kept in a fixed amount of space and overwritten automatically as new entries arrive.
          </li>
        </List>
      </Section>

      <Section title="What is not done with it">
        <List>
          <li>No ads, no selling or renting your data, no analytics or tracking scripts.</li>
          <li>Your documents and conversations are not used to train AI models here.</li>
          <li>
            One cookie: the sign-in cookie, which keeps you signed in. Your light or dark theme and your last shelf
            and model choice are remembered in your own browser and never sent anywhere.
          </li>
        </List>
      </Section>

      <Section title="Who else receives data">
        <p>
          Some work is done by outside companies. Each one gets only what its task needs, over an encrypted
          connection, and their own privacy terms cover what they receive. Some of them are in other countries,
          so your data may be processed outside your own.
        </p>
        {facts === undefined ? (
          <Skeleton className="h-28 w-full" />
        ) : processors.length > 0 ? (
          <div className="overflow-x-auto rounded-md border border-line/10">
            <table className="w-full text-left text-sm">
              <thead className="bg-line/[0.04] text-muted">
                <tr>
                  <th scope="col" className="px-3 py-2 font-medium">Company</th>
                  <th scope="col" className="px-3 py-2 font-medium">Based in</th>
                  <th scope="col" className="px-3 py-2 font-medium">What it does, and what it receives</th>
                </tr>
              </thead>
              <tbody>
                {processors.map((p) => (
                  <tr key={p.name} className="border-t border-line/10 align-top">
                    <td className="px-3 py-2 font-medium text-strong">{p.name}</td>
                    <td className="px-3 py-2">{p.based_in}</td>
                    <td className="px-3 py-2">{p.purpose}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-muted">The list could not be loaded just now. Reload the page to see it.</p>
        )}
        <p>
          {facts?.hosting ? `The servers are provided by ${facts.hosting}. ` : ""}
          If you add your own AI provider key, your questions go to that provider instead, under your own account
          with them. If you ask from a connected app such as Claude or ChatGPT, that app also sees the question and
          the answer, under its own terms.
        </p>
      </Section>

      {facts?.drive_import && (
        <Section title="Google Drive">
          <p>
            When you import from Google Drive, Google's own window opens and you pick the files. Only the files you
            pick are reachable (the narrow "drive.file" permission). Your browser downloads them and uploads them
            here like any other file. The Google access token stays in your browser and is never sent to this
            server, and nothing else in your Drive is read.
          </p>
          <p>
            {__APP_NAME__}'s use and transfer of information received from Google APIs to any other app will adhere
            to the{" "}
            <a
              href="https://developers.google.com/terms/api-services-user-data-policy"
              target="_blank"
              rel="noreferrer"
              className="underline decoration-line/30 underline-offset-[3px]"
            >
              Google API Services User Data Policy
            </a>
            , including the Limited Use requirements.
          </p>
        </Section>
      )}

      <Section title="How long it is kept, and deleting it">
        <List>
          <li>Everything is kept until you delete it, or until your account is deleted.</li>
          <li>Deleting a document removes its file, its text and its place in the search index and graph.</li>
          <li>Deleting a conversation removes its messages and the assistant's memory of it.</li>
          <li>
            Deleting your account (Account page, at the bottom) removes everything listed above at once: documents,
            conversations, keys, connected apps and usage. A record that an account was deleted, without your email
            address, is kept for security.
          </li>
          <li>
            Encrypted backups are made every night and kept for up to {backupDays} days, so deleted data is gone
            from every copy within {backupDays} days.
          </li>
        </List>
      </Section>

      <Section title="Your rights">
        <p>
          You can see and delete your documents, conversations and account yourself, at any time. You can also ask
          for a copy of your data, for a correction, or for anything on this page to be explained, by writing to{" "}
          <Contact facts={facts} />. Requests are answered within 30 days.
        </p>
        <p>
          If you are in the European Union or the United Kingdom, the GDPR gives you the rights of access,
          correction, deletion, portability and objection, and the right to complain to your data protection
          authority. Your data is processed to provide the service you signed up for (a contract), and server logs
          are kept to keep the service secure (a legitimate interest).
        </p>
      </Section>

      <Section title="Security">
        <p>
          Connections use HTTPS. Passwords are hashed, provider keys are encrypted, backups are encrypted, and
          accounts are kept apart from each other at every layer. No system is perfectly secure; if a breach ever
          affects your data, you will be told.
        </p>
      </Section>

      <Section title="Children">
        <p>{__APP_NAME__} is not meant for children under 13, and does not knowingly keep data about them.</p>
      </Section>

      <Section title="Changes">
        <p>
          If this page changes, the date at the top changes too. If a change matters, for example a new kind of
          data or a new company receiving it, it will be announced on the site before it takes effect.
        </p>
      </Section>
    </Page>
  );
}

export function Terms() {
  const facts = useFacts();

  return (
    <Page title="Terms of use">
      <p>
        These terms apply when you use {__APP_NAME__}. By creating an account you agree to them. They are short on
        purpose.
      </p>

      <Section title="The service">
        <p>
          {__APP_NAME__} answers questions about the documents you add, citing the passages it used. It may also
          search the web when your documents don't have the answer, and says so when it does. Answers are written
          by AI models and can be wrong or incomplete, so check the cited sources before relying on one. Nothing
          here is professional advice: for legal, medical, financial or other decisions that matter, ask a
          qualified person.
        </p>
      </Section>

      <Section title="Your account">
        <List>
          <li>One person per account. Keep your password and API keys to yourself.</li>
          <li>You are responsible for what is done with your account and your keys.</li>
          <li>Tell us at <Contact facts={facts} /> if you think someone else has used your account.</li>
        </List>
      </Section>

      <Section title="Your content">
        <p>
          Your documents and conversations stay yours. You let {__APP_NAME__} store and process them only to run
          the service for you, which includes sending text to the companies listed in the{" "}
          <Link to="/privacy" className="underline decoration-line/30 underline-offset-[3px]">
            privacy policy
          </Link>
          . Only add material you have the right to use, and don't add other people's personal data unless you are
          allowed to.
        </p>
      </Section>

      <Section title="Fair use">
        <p>Don't use {__APP_NAME__} to:</p>
        <List>
          <li>break the law, or store or spread illegal material;</li>
          <li>harm, harass or deceive others;</li>
          <li>upload malware, or try to break into the service or reach other users' data;</li>
          <li>get around the usage limits, for example with many accounts or automated sign-ups;</li>
          <li>overload the service, or resell it without permission.</li>
        </List>
        <p>Safety checks may decline some questions. Accounts that break these rules may be suspended or closed.</p>
      </Section>

      <Section title="Availability and limits">
        <p>
          The service is free and comes with usage limits, shown on your account page. It is provided as it is,
          without guarantees: it may be unavailable at times, and features may change or end. Keep your own copies
          of files that matter; the service is not a backup.
        </p>
      </Section>

      <Section title="Outside services">
        <p>
          Web search results come from an outside search service, and apps you connect (such as Claude or ChatGPT)
          have their own terms. {__APP_NAME__} is not responsible for their content or their behaviour.
        </p>
      </Section>

      <Section title="Liability">
        <p>
          As far as the law allows, {operatorOf(facts)} {facts?.operator ? "is" : "are"} not liable for indirect
          or consequential losses, lost data or lost profits from using the service. Nothing in these terms limits
          rights you have by law that cannot be limited.
        </p>
      </Section>

      <Section title="Ending">
        <p>
          You can delete your account at any time from the Account page; everything in it is deleted with it. An
          account that breaks these terms may be closed, with notice where possible.
        </p>
      </Section>

      <Section title="Changes and law">
        <p>
          If these terms change, the date at the top changes, and a change that matters will be announced on the
          site first. Using the service after that means you accept the new terms.
          {facts?.country ? ` These terms are governed by the laws of ${facts.country}.` : ""}
        </p>
      </Section>

      <Section title="Contact">
        <p>
          Questions about these terms: <Contact facts={facts} />.
        </p>
      </Section>
    </Page>
  );
}
