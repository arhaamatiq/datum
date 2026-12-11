pipeline {
    agent any

    environment {
        DATABASE_URL = 'postgres://datum:datum_dev@localhost:55442/datum?sslmode=disable'
        NEXT_TELEMETRY_DISABLED = '1'
    }

    options {
        timestamps()
        timeout(time: 20, unit: 'MINUTES')
        disableConcurrentBuilds()
    }

    stages {
        stage('Start PostgreSQL 17') {
            steps {
                sh 'docker compose up -d postgres'
                sh '''
                    for i in $(seq 1 20); do
                        docker exec datum-postgres pg_isready -U datum -d datum && exit 0
                        sleep 2
                    done
                    exit 1
                '''
            }
        }

        stage('Migrations & Concurrency Verification') {
            steps {
                dir('apps/console') {
                    sh 'npm ci --no-audit --no-fund'
                    sh 'npm run db:migrate'
                    sh 'npm run db:seed'
                }
                sh 'python3 scripts/test_migrations.py'
            }
        }

        stage('Parallel Build & Test') {
            parallel {
                stage('Next.js Console') {
                    steps {
                        dir('apps/console') {
                            sh 'npm run typecheck'
                            sh 'npm run build'
                        }
                    }
                }
                stage('Go Exchange Service') {
                    steps {
                        dir('services/exchange') {
                            sh 'go vet ./...'
                            sh 'go test -race -v ./...'
                            sh 'go build -o bin/exchange ./cmd/exchange'
                        }
                    }
                }
            }
        }

        stage('Validate Containers & K8s Manifests') {
            steps {
                sh 'docker compose config -q'
                sh 'ls -la deploy/k8s/*.yaml'
            }
        }
    }

    post {
        always {
            echo 'Datum Build 2 Jenkins pipeline complete.'
        }
    }
}
